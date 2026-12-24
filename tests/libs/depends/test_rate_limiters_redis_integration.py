"""
Isolated Redis integration for per-client rate limiting, SCRIPT FLUSH, and idle expiry.
Skipped when Docker is unavailable.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import from_url as redis_from_url

from portal.config import settings
from portal.libs.consts.cache_keys import CacheKeys
from portal.libs.depends.rate_limiters import RedisRateLimiterDependency, create_redis_rate_limiters
from portal.libs.rate_limit.config import RateLimiterConfig, RateLimitersConfig, RateLimitWindow
from portal.libs.rate_limit.gateway import RateLimiterGateway
from portal.libs.utils.lifespan import lifespan
from tests.fixtures.redis_server import redis_url as redis_url


def _tight_config() -> RateLimitersConfig:
    window = RateLimitWindow(times=1, seconds=60)
    group = RateLimiterConfig(short=window, medium=window, long=window)
    return RateLimitersConfig(default=group, read=group, write=group)


def _public_mounted_app() -> FastAPI:
    api = FastAPI()

    @api.get("/v1/probe", dependencies=[Depends(RedisRateLimiterDependency("write"))])
    async def api_probe():
        return {"ok": True}

    admin = FastAPI()

    @admin.get("/api/v1/probe", dependencies=[Depends(RedisRateLimiterDependency("default"))])
    async def admin_probe():
        return {"ok": True}

    public = FastAPI()
    public.mount("/api", api)
    public.mount("/admin", admin)
    return public


@pytest.mark.asyncio
async def test_mounted_api_and_admin_return_429_through_public_app(redis_url: str, monkeypatch: pytest.MonkeyPatch):
    prefix = f"rooted-rl-mount-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "REDIS_URL", redis_url)
    monkeypatch.setattr(CacheKeys, "NAMESPACE", prefix)
    monkeypatch.setattr(settings, "RATE_LIMITER_REDIS_DB", 0)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", None)

    app = _public_mounted_app()
    async with lifespan(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/probe")).status_code == 200
            assert (await client.get("/api/v1/probe")).status_code == 429
            assert (await client.get("/admin/api/v1/probe")).status_code == 200
            assert (await client.get("/admin/api/v1/probe")).status_code == 429


@pytest.mark.asyncio
async def test_one_client_exhausting_quota_does_not_affect_another(redis_url: str, monkeypatch: pytest.MonkeyPatch):
    prefix = f"rooted-rl-iso-{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "REDIS_URL", redis_url)
    monkeypatch.setattr(CacheKeys, "NAMESPACE", prefix)
    monkeypatch.setattr(settings, "RATE_LIMITER_REDIS_DB", 0)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "True-Client-IP")

    app = _public_mounted_app()
    async with lifespan(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/probe", headers={"True-Client-IP": "198.51.100.1"})).status_code == 200
            assert (await client.get("/api/v1/probe", headers={"True-Client-IP": "198.51.100.1"})).status_code == 429
            assert (await client.get("/api/v1/probe", headers={"True-Client-IP": "198.51.100.2"})).status_code == 200


@pytest.mark.asyncio
async def test_script_flush_reloads_without_fallback(redis_url: str, monkeypatch: pytest.MonkeyPatch):
    prefix = f"rooted-rl-flush-{uuid.uuid4().hex}"
    monkeypatch.setattr(CacheKeys, "NAMESPACE", prefix)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())

    redis = redis_from_url(redis_url, db=0, encoding="utf-8", decode_responses=True)
    memory_hits = {"n": 0}

    class _MemoryProbe:
        async def try_acquire_async(self, name: str, blocking: bool = False) -> bool:
            memory_hits["n"] += 1
            return True

    try:
        redis_limiters = await create_redis_rate_limiters(redis)
        gateway = RateLimiterGateway(
            memory_limiters={"write": [_MemoryProbe()]}, redis_limiters=redis_limiters, redis_timeout_seconds=1.0, redis_retry_seconds=30.0
        )
        assert await gateway.acquire("write", "10.0.0.1:/flush") is True
        await redis.script_flush()
        assert await gateway.acquire("write", "10.0.0.2:/flush") is True
        assert memory_hits["n"] == 0
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_redis_idle_client_key_expires(redis_url: str, monkeypatch: pytest.MonkeyPatch):
    prefix = f"rooted-rl-ttl-{uuid.uuid4().hex}"
    monkeypatch.setattr(CacheKeys, "NAMESPACE", prefix)
    window = RateLimitWindow(times=1, seconds=1)
    group = RateLimiterConfig(short=window, medium=window, long=window)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", RateLimitersConfig(default=group, read=group, write=group))

    redis = redis_from_url(redis_url, db=0, encoding="utf-8", decode_responses=True)
    try:
        limiter = (await create_redis_rate_limiters(redis))["write"][0]
        assert await limiter.try_acquire_async("10.0.0.9:/ttl") is True
        keys = [key async for key in redis.scan_iter(match=f"{prefix}:{settings.ENV}:rate_limiter:*")]
        assert len(keys) == 1
        await asyncio.sleep(1.2)
        keys_after = [key async for key in redis.scan_iter(match=f"{prefix}:{settings.ENV}:rate_limiter:*")]
        assert keys_after == []
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_lifespan_without_redis_still_limits(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "REDIS_URL", None)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", None)

    app = _public_mounted_app()
    async with lifespan(app):
        gateway = app.state.rate_limiter_gateway
        assert gateway.has_redis_limiters() is False
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/probe")).status_code == 200
            assert (await client.get("/api/v1/probe")).status_code == 429


@pytest.mark.asyncio
async def test_shared_db_limits_same_client_per_environment(redis_url, monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", redis_url)
    monkeypatch.setattr(settings, "RATE_LIMITER_REDIS_DB", 0)
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", None)
    for env in ("stg", "prod"):
        monkeypatch.setattr(settings, "ENV", env)
        app = _public_mounted_app()
        async with lifespan(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.get("/api/v1/probe")).status_code == 200
                assert (await client.get("/api/v1/probe")).status_code == 429
        async with redis_from_url(redis_url) as redis:
            assert await redis.keys(f"rooted:{env}:rate_limiter:write:*")


@pytest.mark.asyncio
async def test_release_gives_back_one_request_of_that_client_only(redis_url: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(CacheKeys, "NAMESPACE", f"rooted-rl-release-{uuid.uuid4().hex}")
    monkeypatch.setattr(settings, "RATE_LIMITERS_CONFIG", _tight_config())
    redis = redis_from_url(redis_url)
    try:
        gateway = RateLimiterGateway(memory_limiters={}, redis_limiters=await create_redis_rate_limiters(redis))
        assert await gateway.acquire("write", "a")
        assert await gateway.acquire("write", "b")

        await gateway.release("write", "a")

        assert await gateway.acquire("write", "a")
        assert not await gateway.acquire("write", "a")
        assert not await gateway.acquire("write", "b")
    finally:
        await redis.aclose()
