"""Environment isolation on one Redis database."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from portal.config import settings
from portal.infrastructure.cache.locale_cache import LocaleCache
from portal.infrastructure.cache.setting_cache import SettingCache
from portal.libs.database import RedisPool
from portal.providers.member_refresh_app_binding_provider import MemberRefreshAppBindingProvider
from portal.providers.token_blacklist_provider import TokenBlacklistProvider
from tests.fixtures.redis_server import redis_url as redis_url


@pytest.mark.asyncio
async def test_locale_bulk_delete_rejects_foreign_and_legacy_keys(redis_url, monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", redis_url)
    monkeypatch.setattr(settings, "REDIS_DB", 0)
    monkeypatch.setattr(settings, "ENV", "stg")
    pool = RedisPool()
    async with pool.create() as redis:
        keys = ["rooted:stg:locale:en", "rooted:prod:locale:en", "rooted-core-api:locale:en"]
        await redis.mset(dict.fromkeys(keys, "value"))
        await redis.sadd("rooted:stg:locale:lang_keys:v1", *keys)
        await LocaleCache(pool).clear()
        assert await redis.mget(keys) == [None, "value", "value"]


@pytest.mark.asyncio
async def test_shared_db_isolates_settings_and_session_state(redis_url, monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", redis_url)
    monkeypatch.setattr(settings, "REDIS_DB", 0)
    pool = RedisPool()
    family = uuid.uuid4()
    async with pool.create() as redis:
        cache = SettingCache(pool)
        bindings = MemberRefreshAppBindingProvider(pool)
        blacklist = TokenBlacklistProvider(pool)
        monkeypatch.setattr(settings, "ENV", "stg")
        await cache.set_value("app", "policy", "beta", ex=60)
        await bindings.bind(family, "beta")
        assert await blacklist.add_to_blacklist("same-token", datetime.now(UTC) + timedelta(minutes=5))

        monkeypatch.setattr(settings, "ENV", "prod")
        assert await bindings.get_app_code(family) is None
        assert not await blacklist.is_blacklisted("same-token")
        hit, _, reservation = await cache.lookup_for_fill("app", "policy")
        assert not hit and reservation
        await cache.fill("app", "policy", reservation, "live", 600)
        await bindings.bind(family, "live")
        assert 0 < await redis.ttl("rooted:stg:setting:app:policy") <= 60
        assert 500 < await redis.ttl("rooted:prod:setting:app:policy") <= 600

        monkeypatch.setattr(settings, "ENV", "stg")
        assert await blacklist.is_blacklisted("same-token")
        assert await bindings.get_app_code(family) == "beta"
        assert await cache.get_value("app", "policy") == "beta"
        await bindings.clear(family)
        await cache.invalidate("app", "policy")
        assert await cache.lookup("app", "policy") == (False, None)
        assert await bindings.get_app_code(family) is None

        monkeypatch.setattr(settings, "ENV", "prod")
        assert await cache.get_value("app", "policy") == "live"
        assert await bindings.get_app_code(family) == "live"
