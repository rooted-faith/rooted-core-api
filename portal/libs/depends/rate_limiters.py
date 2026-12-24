"""
Rate limiters dependencies for API endpoints.

Rate limiters strategy:
1. Short-term rate limiting (1 second): Prevent sudden traffic, protect system stability
2. Medium-term rate limiting (30 seconds): Smooth traffic, avoid too many requests in a short period of time
3. Long-term rate limiting (1 hour): Total control, prevent long-term abuse

Different endpoint types rate limiters strategy:
- Read endpoint: Looser, because read operations are less burdened on the system
- Write endpoint: Stricter, because write operations need more resources

Limiters keep one sliding-window key per client identifier (resolved client IP + path).
When REDIS_URL is set, Redis is primary and shared across workers; on Redis failure the
gateway falls back to per-worker in-memory limiters. Lifespan attaches the gateway to
the public app and every mounted sub-app (request.app is the sub-app inside mounts).

Configuration file location: env/rate_limiters.yaml
"""

from uuid import UUID

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import HTTPException
from redis.asyncio import Redis
from starlette.routing import Mount

from portal.config import settings
from portal.domain.feedback.constants import FEEDBACK_ACCOUNT_DAILY_LIMIT, FEEDBACK_GUEST_DAILY_LIMIT
from portal.libs.client_ip import resolved_client_ip
from portal.libs.rate_limit.config import RateLimiterConfig, RateLimitersConfig, RateLimitWindow
from portal.libs.rate_limit.gateway import RateLimiterGateway
from portal.libs.rate_limit.sliding_window import MemorySlidingWindowLimiter, RedisSlidingWindowLimiter


async def default_identifier(request: Request) -> str:
    """
    Identifier for rate limit key: resolved client IP + path.
    Requests without a usable address share "unknown".
    """
    client_ip = resolved_client_ip(request, trusted_header=settings.TRUSTED_CLIENT_IP_HEADER)
    return f"{client_ip or 'unknown'}:{request.scope['path']}"


def get_rate_limiters_config(config_type: str = "default") -> RateLimiterConfig:
    """
    Get rate limiter config from configuration file

    :param config_type: Configuration type (default, read, write, admin)
    :return:
    """
    if not settings.RATE_LIMITERS_CONFIG:
        return RateLimiterConfig(
            short=RateLimitWindow(times=3, seconds=1), medium=RateLimitWindow(times=20, seconds=30), long=RateLimitWindow(times=400, seconds=3600)
        )

    config_map = {"default": settings.RATE_LIMITERS_CONFIG.default, "read": settings.RATE_LIMITERS_CONFIG.read, "write": settings.RATE_LIMITERS_CONFIG.write}
    return config_map.get(config_type, settings.RATE_LIMITERS_CONFIG.default)


def _daily(times: int) -> RateLimiterConfig:
    window = RateLimitWindow(times=times, seconds=24 * 60 * 60)
    return RateLimiterConfig(short=window, medium=window, long=window)


# Product limits, not deployment tuning, so rate_limiters.yaml cannot change them.
FEEDBACK_ACCOUNT = "feedback_account"
FEEDBACK_GUEST = "feedback_guest"
_FEEDBACK_CONFIGS = {FEEDBACK_ACCOUNT: _daily(FEEDBACK_ACCOUNT_DAILY_LIMIT), FEEDBACK_GUEST: _daily(FEEDBACK_GUEST_DAILY_LIMIT)}


def create_memory_rate_limiters(full_config: RateLimitersConfig | None = None) -> dict[str, list[MemorySlidingWindowLimiter]]:
    """
    Create per-process in-memory limiters for default, read, write, and the daily feedback quotas.

    :param full_config: optional full config; otherwise settings / built-in defaults
    :return: Dict mapping config_type to its limiters
    """
    result: dict[str, list[MemorySlidingWindowLimiter]] = {}
    for config_type in ("default", "read", "write"):
        config = getattr(full_config, config_type) if full_config is not None else get_rate_limiters_config(config_type)
        result[config_type] = [MemorySlidingWindowLimiter(config)]
    result.update({config_type: [MemorySlidingWindowLimiter(config)] for config_type, config in _FEEDBACK_CONFIGS.items()})
    return result


async def create_redis_rate_limiters(redis: Redis) -> dict[str, list[RedisSlidingWindowLimiter]]:
    """
    Create Redis-backed limiters for default, read, write, and the daily feedback quotas.

    :param redis: Async Redis client (redis.asyncio.Redis)
    :return: Dict mapping config_type to its limiters
    """
    configs = {config_type: get_rate_limiters_config(config_type) for config_type in ("default", "read", "write")} | _FEEDBACK_CONFIGS
    return {config_type: [RedisSlidingWindowLimiter(redis, config_type, config)] for config_type, config in configs.items()}


def attach_rate_limiters(app: FastAPI, gateway: RateLimiterGateway | None) -> None:
    """
    Set the rate limiter gateway on the app and every mounted FastAPI sub-app.
    Inside a mounted app, request.app is the sub-app, so the root app's state alone is not visible there.
    """
    app.state.rate_limiter_gateway = gateway
    for route in app.routes:
        if isinstance(route, Mount) and isinstance(route.app, FastAPI):
            attach_rate_limiters(route.app, gateway)


class RedisRateLimiterDependency:
    """
    FastAPI dependency that applies rate limiters for a config type via the attached gateway.
    """

    def __init__(self, config_type: str):
        self.config_type = config_type

    async def __call__(self, request: Request) -> None:
        gateway: RateLimiterGateway | None = getattr(request.app.state, "rate_limiter_gateway", None)
        if gateway is None:
            return
        identifier = await default_identifier(request)
        if not await gateway.acquire(self.config_type, identifier):
            raise HTTPException(status_code=429, detail="Too Many Requests")


class DailyFeedbackQuota:
    """
    Rolling 24-hour feedback allowance: per End user when signed in, else per client IP.
    The IP and the counters live only in the limiter, never in a feedback record.
    """

    def __init__(self, request: Request):
        self._request = request

    async def take(self, user_id: UUID | None) -> bool:
        gateway: RateLimiterGateway | None = getattr(self._request.app.state, "rate_limiter_gateway", None)
        return gateway is None or await gateway.acquire(*self._key(user_id))

    async def refund(self, user_id: UUID | None) -> None:
        gateway: RateLimiterGateway | None = getattr(self._request.app.state, "rate_limiter_gateway", None)
        if gateway is not None:
            await gateway.release(*self._key(user_id))

    def _key(self, user_id: UUID | None) -> tuple[str, str]:
        if user_id is not None:
            return FEEDBACK_ACCOUNT, str(user_id)
        client_ip = resolved_client_ip(self._request, trusted_header=settings.TRUSTED_CLIENT_IP_HEADER)
        return FEEDBACK_GUEST, client_ip or "unknown"


# Default rate limiter (for general endpoints)
DEFAULT_RATE_LIMITERS = [Depends(RedisRateLimiterDependency("default"))]
# Read endpoint rate limiter (looser)
READ_RATE_LIMITERS = [Depends(RedisRateLimiterDependency("read"))]
# Write endpoint rate limiter (stricter)
WRITE_RATE_LIMITERS = [Depends(RedisRateLimiterDependency("write"))]
