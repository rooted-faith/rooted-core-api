"""
Redis cache for system setting values.
"""

import json
from typing import Any, Optional
from uuid import uuid4

from redis.asyncio import Redis

from portal.config import settings
from portal.libs.consts.cache_keys import CacheExpiry, CacheKeys
from portal.libs.contexts.post_commit_context import defer_until_commit
from portal.libs.database import RedisPool

# These markers cannot collide with a JSON-encoded setting, including a string or null.
_MARKER = "pending:"
_REPLACE_IF_CURRENT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if #ARGV == 1 then return redis.call('DEL', KEYS[1]) end
return redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
"""


class SettingCache:
    """Per-key JSON value cache for system settings."""

    def __init__(self, redis_client: RedisPool):
        self._redis: Redis = redis_client.create(db=settings.REDIS_DB)

    @staticmethod
    def _cache_key(namespace: str, setting_key: str) -> str:
        return CacheKeys(resource="setting").add_attribute(namespace).add_attribute(setting_key).build()

    async def get_value(self, namespace: str, setting_key: str) -> Optional[Any]:
        _, value = await self.lookup(namespace, setting_key)
        return value

    async def lookup(self, namespace: str, setting_key: str) -> tuple[bool, Any]:
        """
        (hit, value): tells a cached JSON null apart from a missing key.
        :param namespace:
        :param setting_key:
        :return:
        """
        raw = await self._redis.get(self._cache_key(namespace, setting_key))
        if raw is None:
            return False, None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if raw.startswith(_MARKER):
            return False, None
        return True, json.loads(raw)

    async def lookup_for_fill(self, namespace: str, setting_key: str) -> tuple[bool, Any, str | None]:
        """Reserve a miss before reading the database. Concurrent readers may read but cannot overwrite a newer value."""
        hit, value = await self.lookup(namespace, setting_key)
        if hit:
            return True, value, None
        token = _MARKER + uuid4().hex
        reserved = await self._redis.set(self._cache_key(namespace, setting_key), token, nx=True, ex=10)
        return False, None, token if reserved else None

    async def fill(self, namespace: str, setting_key: str, token: str, value: Any, ex: int) -> None:
        await self._redis.eval(_REPLACE_IF_CURRENT, 1, self._cache_key(namespace, setting_key), token, json.dumps(value), ex)

    async def set_value(self, namespace: str, setting_key: str, value: Any, ex: int = CacheExpiry.DAY) -> None:
        await self._redis.set(self._cache_key(namespace, setting_key), json.dumps(value), ex=ex)

    async def invalidate(self, namespace: str, setting_key: str) -> None:
        key = self._cache_key(namespace, setting_key)
        token = _MARKER + uuid4().hex

        async def clear_after_commit() -> None:
            await self._redis.eval(_REPLACE_IF_CURRENT, 1, key, token)

        if defer_until_commit(clear_after_commit):
            # Replace both cached values and in-flight reservations. Readers bypass the cache until commit.
            # On rollback or a lost callback the marker expires and reads can populate the key again.
            await self._redis.set(key, token, ex=60)
        else:
            await self._redis.delete(key)
