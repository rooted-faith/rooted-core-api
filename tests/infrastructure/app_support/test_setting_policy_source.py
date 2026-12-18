"""Real adapters behind the App support policy source (ROO-171, ROO-183): the database loader, the cache lookup, and the DI wiring."""

import asyncio
import json

import pytest
from dependency_injector import providers

from portal.container import Container
from portal.domain.app_support.constants import AppSupportEnforcement
from portal.infrastructure.app_support import setting_policy_source
from portal.infrastructure.app_support.setting_policy_source import SessionSettingLoader
from portal.infrastructure.cache.setting_cache import SettingCache
from portal.libs.contexts.post_commit_context import open_post_commit_queue, pending_post_commit, reset_post_commit_queue


class _FakeSession:
    def __init__(self) -> None:
        self.closed = 0

    async def close(self) -> None:
        self.closed += 1


class _FakeRepository:
    behaviour = "return"

    def __init__(self, session) -> None:
        self.session = session

    async def get_by_namespace_key(self, namespace: str, setting_key: str):
        if self.behaviour == "raise":
            raise ConnectionRefusedError("database is unavailable")
        if self.behaviour == "hang":
            await asyncio.sleep(60)
        return (namespace, setting_key)


@pytest.fixture
def session(monkeypatch) -> _FakeSession:
    monkeypatch.setattr(setting_policy_source, "SettingRepository", _FakeRepository)
    return _FakeSession()


@pytest.mark.asyncio
@pytest.mark.parametrize("behaviour", ["return", "raise", "hang"])
async def test_the_loader_always_closes_its_own_session(session, behaviour, monkeypatch):
    monkeypatch.setattr(_FakeRepository, "behaviour", behaviour)
    loader = SessionSettingLoader(session_factory=lambda: session)

    if behaviour == "return":
        assert await loader("app_support", "ios") == ("app_support", "ios")
    elif behaviour == "raise":
        with pytest.raises(ConnectionRefusedError):
            await loader("app_support", "ios")
    else:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await loader("app_support", "ios")

    assert session.closed == 1


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ex: dict[str, int] = {}

    async def get(self, key: str):
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int, nx: bool = False) -> bool:
        if nx and key in self.store:
            return False
        self.store[key] = value
        self.ex[key] = ex
        return True

    async def eval(self, script, numkeys, key, token, *args):
        if self.store.get(key) != token:
            return 0
        if args:
            return await self.set(key, *args)
        del self.store[key]
        return 1


class _FakeRedisPool:
    def __init__(self, redis: _FakeRedis) -> None:
        self._redis = redis

    def create(self, db: int = 0) -> _FakeRedis:
        return self._redis


@pytest.mark.asyncio
async def test_cache_lookup_tells_a_missing_key_from_a_cached_value_and_honours_the_ttl():
    redis = _FakeRedis()
    cache = SettingCache(redis_client=_FakeRedisPool(redis))

    missing = await cache.lookup("app_support", "ios")
    await cache.set_value("app_support", "ios", {"minimum_build": 1}, ex=604800)
    hit = await cache.lookup("app_support", "ios")

    assert missing == (False, None)
    assert hit == (True, {"minimum_build": 1})
    assert list(redis.ex.values()) == [604800]


@pytest.mark.asyncio
async def test_policy_cache_miss_uses_separate_cache_and_database_timeouts(mocker):
    cache = SettingCache(redis_client=_FakeRedisPool(_FakeRedis()))
    source = setting_policy_source.SettingAppSupportPolicySource(
        environment="stg", setting_cache=cache, load_setting=mocker.AsyncMock(side_effect=TimeoutError)
    )
    timeout = mocker.spy(asyncio, "timeout")

    assert await source.get(setting_policy_source.AppPlatform.ANDROID) is None
    assert timeout.call_args_list == [mocker.call(0.5), mocker.call(5.0)]


@pytest.mark.asyncio
async def test_the_real_container_reads_the_enforcement_mode_from_settings_at_call_time():
    """ROO-183: the wired service takes no startup mode; the same singleton follows the stored setting."""
    redis = _FakeRedis()
    container = Container()
    container.redis_client.override(providers.Object(_FakeRedisPool(redis)))
    key = SettingCache._cache_key
    redis.store[key("app_support", "ios")] = json.dumps({"minimum_build": 0, "update_instructions": "Install the newest build."})
    redis.store[key("app_support", "enforcement")] = json.dumps("enforced")
    service = container.app_support_service()

    enforced = await service.get_policy("ios")
    redis.store[key("app_support", "enforcement")] = json.dumps("compatible")
    relaxed = await container.app_support_service().get_policy("ios")

    assert enforced.enforcement is AppSupportEnforcement.ENFORCED
    assert relaxed.enforcement is AppSupportEnforcement.COMPATIBLE
    assert container.app_support_service() is service


@pytest.mark.asyncio
async def test_admin_save_blocks_stale_fills_and_only_invalidates_the_edited_setting():
    redis = _FakeRedis()
    reader = SettingCache(_FakeRedisPool(redis))
    writer = SettingCache(_FakeRedisPool(redis))
    key = ("app_support", "ios")
    await reader.set_value("app_support", "android", 7)
    await reader.set_value("other", "ios", 8)
    _, _, old = await reader.lookup_for_fill(*key)
    assert old is not None

    ctx = open_post_commit_queue()
    try:
        await writer.invalidate(*key)
        assert await reader.lookup_for_fill(*key) == (False, None, None)
        for callback in pending_post_commit():
            await callback()
    finally:
        reset_post_commit_queue(ctx)

    await reader.fill(*key, old, 1, ex=604800)
    assert await reader.lookup(*key) == (False, None)
    _, _, fresh = await reader.lookup_for_fill(*key)
    assert fresh is not None
    await reader.fill(*key, fresh, 2, ex=604800)
    assert await reader.get_value(*key) == 2
    assert await reader.get_value("app_support", "android") == 7
    assert await reader.get_value("other", "ios") == 8
