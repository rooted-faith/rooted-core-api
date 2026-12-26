"""
Redis store for start evidence of a Daily devotion (ADR 0020): one key per End user and lesson date. No private writing.
"""

import asyncio
import json
from datetime import UTC, date, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from portal.config import settings
from portal.domain.devotion.entities import StartEvidence
from portal.domain.devotion.ports import StartEvidenceUnavailableError
from portal.libs.consts.cache_keys import CacheKeys
from portal.libs.database import RedisPool

# The Redis client has no read timeout of its own; a hung Redis must not hang the request.
TIMEOUT_SECONDS = 0.5

# TimeoutError (from asyncio.timeout) is an OSError.
_REDIS_ERRORS = (RedisError, OSError)

# Atomic, so concurrent starts agree on one record. The stored deadline is compared with the caller's clock as well,
# because the Redis TTL can lag behind it.
_KEEP_LIVE_OR_SAVE_LUA = """
local stored = redis.call('GET', KEYS[1])
if stored and cjson.decode(stored)['expires_at'] > tonumber(ARGV[2]) then
  return stored
end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[3])
return ARGV[1]
"""


class StartEvidenceCache:
    """Start evidence that disappears when its grace period ends."""

    def __init__(self, redis_client: RedisPool):
        self._redis: Redis = redis_client.create(db=settings.REDIS_DB)

    @staticmethod
    def _cache_key(user_id: UUID, lesson_date: date) -> str:
        return CacheKeys(resource="devotion_start").add_attribute(str(user_id)).add_attribute(lesson_date.isoformat()).build()

    @staticmethod
    def _decode(lesson_date: date, value: str) -> StartEvidence:
        stored = json.loads(value)
        return StartEvidence(date=lesson_date, time_zone=stored["time_zone"], expires_at=datetime.fromtimestamp(stored["expires_at"], UTC))

    async def get(self, user_id: UUID, lesson_date: date) -> StartEvidence | None:
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                value = await self._redis.get(self._cache_key(user_id, lesson_date))
        except _REDIS_ERRORS as exc:
            raise StartEvidenceUnavailableError from exc
        return None if value is None else self._decode(lesson_date, value)

    async def keep_live_or_save(self, user_id: UUID, evidence: StartEvidence, now: datetime) -> StartEvidence:
        value = json.dumps({"time_zone": evidence.time_zone, "expires_at": evidence.expires_at.timestamp()})
        ttl_ms = int((evidence.expires_at - now).total_seconds() * 1000)
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                kept = await self._redis.eval(_KEEP_LIVE_OR_SAVE_LUA, 1, self._cache_key(user_id, evidence.date), value, now.timestamp(), ttl_ms)
        except _REDIS_ERRORS as exc:
            raise StartEvidenceUnavailableError from exc
        return self._decode(evidence.date, kept)
