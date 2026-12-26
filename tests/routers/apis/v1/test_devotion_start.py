"""
Start a Daily devotion and ask whether it can still be completed (ROO-448, ADR 0020), through HTTP against a real Redis.
The server clock is controlled. Skipped when Docker is unavailable.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from dependency_injector import providers
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from portal.application.auth.results import HeaderInfo
from portal.application.devotion.daily_lesson_start_service import DailyLessonStartService
from portal.config import settings
from portal.container import Container
from portal.domain.app.entities import EndUser
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.cache.start_evidence_cache import StartEvidenceCache
from portal.libs.consts.cache_keys import CacheKeys
from portal.libs.contexts.request_context import RequestContext
from portal.libs.contexts.user_context import UserContext
from portal.libs.database import RedisPool
from portal.routers.apis.v1 import devotion as devotion_router_module
from tests.application.devotion.test_devotion_service import StubEndUserRepository
from tests.fixtures.redis_server import redis_url as redis_url

TORONTO = "America/Toronto"  # UTC-4 in September
TAIPEI = "Asia/Taipei"  # UTC+8
LESSON = "2026-09-09"


class DevotionApi:
    """One reader's app talking to the API, with a server clock and a Redis connection the test controls."""

    def __init__(self, client: AsyncClient, connect):
        self._client = client
        self._connect = connect
        self.reader = "alice"
        self.now = datetime.fromisoformat("2026-09-10T03:58:00Z")

    def at(self, instant: str) -> "DevotionApi":
        self.now = datetime.fromisoformat(instant)
        return self

    def connect_redis(self, url: str) -> None:
        self._connect(url)

    async def start(self, lesson_date: str = LESSON, time_zone: str | None = TORONTO):
        return await self._client.post(f"/api/v1/devotion/lessons/{lesson_date}/start", headers=self._headers(time_zone))

    async def eligibility(self, lesson_date: str = LESSON, time_zone: str | None = TORONTO):
        return await self._client.get(f"/api/v1/devotion/lessons/{lesson_date}/completion-eligibility", headers=self._headers(time_zone))

    async def is_eligible(self, lesson_date: str = LESSON, time_zone: str = TORONTO) -> bool:
        response = await self.eligibility(lesson_date, time_zone)
        assert response.status_code == 200, response.text
        return response.json()["eligible"]

    @staticmethod
    def _headers(time_zone: str | None) -> dict[str, str]:
        return {} if time_zone is None else {"X-Timezone": time_zone}


@pytest_asyncio.fixture
async def api(redis_url, monkeypatch):
    monkeypatch.setattr(CacheKeys, "NAMESPACE", f"rooted-start-{uuid4().hex}")
    monkeypatch.setattr(settings, "REDIS_DB", 0)
    auth_ids = {"alice": uuid4(), "bob": uuid4()}
    end_users = StubEndUserRepository(by_auth_user_id={auth_id: EndUser(id=uuid4(), auth_user_id=auth_id) for auth_id in auth_ids.values()})
    container = Container()
    container.wire(modules=["portal.routers.apis.v1.devotion"])
    clients = []

    def connect(url: str) -> None:
        monkeypatch.setattr(settings, "REDIS_URL", url)
        pool = RedisPool()
        clients.append(pool.create())
        service = DailyLessonStartService(start_evidence_store=StartEvidenceCache(pool), end_user_repository=end_users, now_provider=lambda: devotion_api.now)
        container.daily_lesson_start_service.override(providers.Object(service))

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    @app.middleware("http")
    async def inject_contexts(request, call_next):
        time_zone = request.headers.get("X-Timezone")
        auth_id = auth_ids.get(devotion_api.reader)
        monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone=time_zone)))
        monkeypatch.setattr(devotion_router_module, "get_user_context", lambda: UserContext(user_id=auth_id) if auth_id else None)
        return await call_next(request)

    app.include_router(devotion_router_module.router, prefix="/api/v1/devotion")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        devotion_api = DevotionApi(client, connect)
        connect(redis_url)
        yield devotion_api
    container.unwire()
    for redis_client in clients:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_a_start_before_midnight_can_be_completed_during_the_grace_period(api):
    started = await api.at("2026-09-10T03:58:00Z").start()

    assert started.status_code == 200
    assert started.json() == {"date": LESSON, "timeZone": TORONTO, "expiresAt": "2026-09-10T04:30:00Z"}

    during_grace = await api.at("2026-09-10T04:08:00Z").eligibility()
    assert during_grace.status_code == 200
    assert during_grace.json() == {"date": LESSON, "eligible": True, "expiresAt": "2026-09-10T04:30:00Z"}


@pytest.mark.asyncio
async def test_the_grace_period_ends_exactly_at_half_past_midnight(api):
    await api.at("2026-09-10T03:58:00Z").start()

    assert await api.at("2026-09-10T04:29:59.999999Z").is_eligible() is True

    expired = await api.at("2026-09-10T04:30:00Z").eligibility()
    assert expired.json() == {"date": LESSON, "eligible": False, "expiresAt": None}


@pytest.mark.asyncio
async def test_yesterday_is_not_eligible_without_a_start_and_cannot_be_started_late(api):
    api.at("2026-09-10T04:00:00Z")  # 00:00 in Toronto
    assert await api.is_eligible() is False

    late = await api.start()

    assert late.status_code == 400
    assert late.json()["error_code"] == "LESSON_START_DATE_NOT_TODAY"
    assert await api.is_eligible() is False


@pytest.mark.asyncio
async def test_tomorrow_cannot_be_started(api):
    response = await api.at("2026-09-10T03:58:00Z").start("2026-09-10")

    assert response.status_code == 400
    assert response.json()["error_code"] == "LESSON_START_DATE_NOT_TODAY"
    assert await api.is_eligible("2026-09-10") is False


@pytest.mark.asyncio
async def test_repeated_starts_keep_the_original_zone_and_deadline(api):
    first = await api.at("2026-09-09T12:00:00Z").start(time_zone=TAIPEI)  # 20:00 in Taipei, 08:00 in Toronto
    assert first.json() == {"date": LESSON, "timeZone": TAIPEI, "expiresAt": "2026-09-09T16:30:00Z"}

    again = await api.at("2026-09-09T13:00:00Z").start(time_zone=TORONTO)

    assert again.status_code == 200
    assert again.json() == first.json()


@pytest.mark.asyncio
async def test_a_new_start_replaces_evidence_whose_deadline_has_passed(api):
    await api.at("2026-09-09T12:00:00Z").start(time_zone=TAIPEI)

    # The Taipei deadline has just passed, and it is still September 9 in Toronto.
    restarted = await api.at("2026-09-09T16:30:00Z").start(time_zone=TORONTO)

    assert restarted.json() == {"date": LESSON, "timeZone": TORONTO, "expiresAt": "2026-09-10T04:30:00Z"}


@pytest.mark.asyncio
async def test_concurrent_starts_agree_on_one_record(api):
    api.at("2026-09-09T12:00:00Z")

    responses = await asyncio.gather(*(api.start(time_zone=zone) for zone in [TAIPEI, TORONTO] * 5))

    assert len({response.json()["expiresAt"] for response in responses}) == 1


@pytest.mark.asyncio
async def test_changing_the_device_time_zone_keeps_the_starting_deadline(api):
    await api.at("2026-09-10T03:58:00Z").start(time_zone=TORONTO)

    # Noon on September 10 in Taipei.
    assert await api.at("2026-09-10T04:08:00Z").is_eligible(time_zone=TAIPEI) is True
    assert await api.at("2026-09-10T04:30:00Z").is_eligible(time_zone=TAIPEI) is False


@pytest.mark.asyncio
async def test_a_zone_where_it_is_still_the_lesson_date_needs_no_evidence(api):
    await api.at("2026-09-10T03:58:00Z").start(time_zone=TORONTO)

    # The Toronto deadline has passed, and it is 21:31 on September 9 in Los Angeles.
    eligibility = await api.at("2026-09-10T04:31:00Z").eligibility(time_zone="America/Los_Angeles")

    assert eligibility.json() == {"date": LESSON, "eligible": True, "expiresAt": None}


@pytest.mark.asyncio
async def test_evidence_belongs_to_one_reader_and_one_date(api):
    await api.at("2026-09-10T03:58:00Z").start()
    api.at("2026-09-10T04:08:00Z")

    assert await api.is_eligible("2026-09-08") is False
    api.reader = "bob"
    assert await api.is_eligible() is False
    api.reader = "alice"
    assert await api.is_eligible() is True


@pytest.mark.asyncio
async def test_midnight_skipped_by_a_clock_change_still_leaves_thirty_minutes(api):
    # Beirut moves from 00:00 to 01:00 on 2026-03-29, so 00:30 does not exist. Midnight is 22:00 UTC.
    started = await api.at("2026-03-28T21:58:00Z").start("2026-03-28", "Asia/Beirut")

    assert started.json()["expiresAt"] == "2026-03-28T22:30:00Z"


@asynccontextmanager
async def _refusing_redis():
    server = await asyncio.start_server(lambda reader, writer: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    yield f"redis://127.0.0.1:{port}"


@asynccontextmanager
async def _silent_redis():
    writers = []
    server = await asyncio.start_server(lambda reader, writer: writers.append(writer), "127.0.0.1", 0)
    try:
        yield f"redis://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    finally:
        for writer in writers:
            writer.close()
        server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("broken_redis", [_refusing_redis, _silent_redis])
async def test_redis_outage_keeps_same_day_eligibility_and_asks_for_a_retry_otherwise(api, redis_url, broken_redis):
    await api.at("2026-09-10T03:50:00Z").start()
    async with broken_redis() as broken_url:
        api.connect_redis(broken_url)

        same_day = await api.at("2026-09-10T03:58:00Z").eligibility()
        assert same_day.json() == {"date": LESSON, "eligible": True, "expiresAt": None}
        unrecorded = await api.start()
        assert (unrecorded.status_code, unrecorded.json()["error_code"]) == (503, "START_EVIDENCE_UNAVAILABLE")

        undecided = await api.at("2026-09-10T04:08:00Z").eligibility()
        assert (undecided.status_code, undecided.json()["error_code"]) == (503, "START_EVIDENCE_UNAVAILABLE")

    api.connect_redis(redis_url)
    assert await api.is_eligible() is True


@pytest.mark.asyncio
async def test_a_start_that_failed_during_an_outage_can_be_retried_before_midnight(api, redis_url):
    async with _refusing_redis() as broken_url:
        api.connect_redis(broken_url)
        assert (await api.at("2026-09-10T03:50:00Z").start()).status_code == 503

    api.connect_redis(redis_url)
    assert (await api.at("2026-09-10T03:59:00Z").start()).status_code == 200
    assert await api.at("2026-09-10T04:08:00Z").is_eligible() is True


@pytest.mark.asyncio
async def test_an_outage_does_not_ask_for_a_retry_once_the_deadline_has_passed_everywhere(api):
    async with _refusing_redis() as broken_url:
        api.connect_redis(broken_url)

        # 00:30 on September 10 comes last at UTC-12.
        assert (await api.at("2026-09-10T12:29:59Z").eligibility()).status_code == 503
        assert await api.at("2026-09-10T12:30:00Z").is_eligible() is False


@pytest.mark.asyncio
@pytest.mark.parametrize("time_zone", [None, "", "Mars/Phobos", "America", "../etc/passwd", "localtime", "A" * 300])
async def test_start_and_eligibility_require_an_iana_time_zone(api, time_zone):
    for response in (await api.start(time_zone=time_zone), await api.eligibility(time_zone=time_zone)):
        assert response.status_code == 400
        assert response.json()["error_code"] == "INVALID_TIME_ZONE"


@pytest.mark.asyncio
async def test_guests_cannot_start_or_ask_for_eligibility(api):
    api.reader = "guest"

    assert (await api.start()).status_code == 401
    assert (await api.eligibility()).status_code == 401


@pytest.mark.asyncio
async def test_redis_drops_the_evidence_at_the_deadline_and_holds_only_zone_and_deadline(api, redis_url):
    await api.at("2026-09-10T03:58:00Z").start()

    async with RedisPool().create() as redis:
        [key] = await redis.keys(f"{CacheKeys.NAMESPACE}:*")
        assert 31 * 60 * 1000 < await redis.pttl(key) <= 32 * 60 * 1000
        assert json.loads(await redis.get(key)).keys() == {"time_zone", "expires_at"}
