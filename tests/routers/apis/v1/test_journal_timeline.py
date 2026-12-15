"""Authenticated HTTP contract for /api/v1/journal/timeline, backed by the real PostgreSQL timeline repository with two End users."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from dependency_injector import providers
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute

from portal.application.journal.timeline_service import JournalTimelineService
from portal.container import Container
from portal.domain.journal.constants import JournalErrorCode
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.journal.diary_repository import DiaryRepository
from portal.infrastructure.persistence.repositories.journal.timeline_repository import JournalTimelineRepository
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import journal_timeline as journal_timeline_router_module
from portal.routers.apis.v1.journal_timeline import router
from tests.application.journal.test_diary_service import StubEndUserRepository
from tests.infrastructure.persistence.db import open_session_or_skip
from tests.infrastructure.persistence.repositories.journal.test_timeline_repository import DAY_1, DAY_2, DAY_3, LOCALE_CODE, _seed

ALICE_AUTH = UUID("aaaaaaaa-0000-0000-0000-000000000001")
BOB_AUTH = UUID("aaaaaaaa-0000-0000-0000-000000000002")
BASE = "/api/v1/journal/timeline"


@pytest_asyncio.fixture
async def db_session():
    session = await open_session_or_skip()
    await session.execute("SELECT 1")
    try:
        yield session
    finally:
        await session.rollback()
        await session.close()


@asynccontextmanager
async def _client(monkeypatch, session, seed) -> AsyncIterator[tuple[httpx.AsyncClient, list]]:
    service = JournalTimelineService(
        timeline_repository=JournalTimelineRepository(session), end_user_repository=StubEndUserRepository({ALICE_AUTH: seed.alice, BOB_AUTH: seed.bob})
    )
    container = Container()
    container.wire(modules=["portal.routers.apis.v1.journal_timeline"])
    container.journal_timeline_service.override(providers.Object(service))
    actor: list[UserContext | None] = [UserContext(user_id=ALICE_AUTH)]
    monkeypatch.setattr(journal_timeline_router_module, "get_user_context", lambda: actor[0])
    monkeypatch.setattr(journal_timeline_router_module, "get_resolved_locale_id", lambda: seed.locale_id)
    monkeypatch.setattr(journal_timeline_router_module, "get_resolved_locale_code", lambda: LOCALE_CODE)

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def _handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    app.include_router(router, prefix="/api/v1/journal")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, actor
    finally:
        container.journal_timeline_service.reset_override()


def test_timeline_routes_require_authentication() -> None:
    routes = {route.path: route for route in router.routes if isinstance(route, APIRoute)}
    for path in ["/timeline", "/timeline/dates", "/timeline/{source}/{record_id}"]:
        auth_config = routes[path].endpoint.__auth_config__
        assert (auth_config.require_auth, auth_config.optional_auth) == (True, False)


@pytest.mark.asyncio
async def test_unauthenticated_requests_return_401(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, actor):
        actor[0] = None
        assert (await client.get(BASE)).status_code == 401
        assert (await client.get(f"{BASE}/dates", params={"from": str(DAY_1), "to": str(DAY_3)})).status_code == 401


@pytest.mark.asyncio
async def test_combined_filters_then_cleared_filters_over_http(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, _):
        filtered = await client.get(BASE, params={"q": "listen", "source": "diary", "date": str(DAY_2)})
        assert filtered.status_code == 200
        body = filtered.json()
        assert (body["total"], body["page"], body["pageSize"], body["totalPages"]) == (1, 0, 20, 1)
        assert [item["id"] for item in body["items"]] == [str(seed.ids["diary_day2_listen"])]
        assert body["items"][0]["source"] == "diary"

        cleared = (await client.get(BASE)).json()
        assert cleared["total"] == 6
        assert {item["source"] for item in cleared["items"]} == {"diary", "devotion"}
        assert str(seed.ids["bob_diary"]) not in {item["id"] for item in cleared["items"]}

        response = next(item for item in cleared["items"] if item["id"] == str(seed.ids["response_day2"]))
        assert response == {
            "source": "devotion",
            "id": str(seed.ids["response_day2"]),
            "date": str(DAY_2),
            "title": None,
            "body": None,
            "reflects": ["I will listen", "Call my sister"],
            "reflectPrompts": ["What is God saying?", "How will you respond?"],
            "passage": {"start": "JHN.3.16", "end": "JHN.3.18", "ref": "Johannes 3:16–3:18"},
            "createdAt": "2198-03-02T06:00:00Z",
            "updatedAt": "2198-03-02T06:00:00Z",
        }


@pytest.mark.asyncio
async def test_pages_have_no_omissions_or_duplicates_over_http(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, _):
        everything = [item["id"] for item in (await client.get(BASE)).json()["items"]]
        paged: list[str] = []
        for page in range(2):
            body = (await client.get(BASE, params={"page": page, "page_size": 4})).json()
            assert (body["total"], body["totalPages"]) == (6, 2)
            paged.extend(item["id"] for item in body["items"])
        assert paged == everything
        assert len(set(paged)) == 6


@pytest.mark.asyncio
async def test_calendar_dates_mark_only_the_callers_record_days(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, actor):
        alice = await client.get(f"{BASE}/dates", params={"from": str(DAY_1), "to": str(DAY_3)})
        assert alice.status_code == 200
        assert alice.json() == {"from": str(DAY_1), "to": str(DAY_3), "dates": [str(DAY_1), str(DAY_2)]}

        actor[0] = UserContext(user_id=BOB_AUTH)
        bob = await client.get(f"{BASE}/dates", params={"from": str(DAY_1), "to": str(DAY_3), "source": "diary"})
        assert bob.json()["dates"] == [str(DAY_2)]


@pytest.mark.asyncio
async def test_detail_reads_own_records_and_hides_other_users(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, _):
        diary = await client.get(f"{BASE}/diary/{seed.ids['diary_day1']}")
        assert diary.status_code == 200
        assert (diary.json()["title"], diary.json()["passage"]) == ("Morning", None)

        response = await client.get(f"{BASE}/devotion/{seed.ids['response_day2']}")
        assert response.status_code == 200
        assert response.json()["passage"]["ref"] == "Johannes 3:16–3:18"

        for path in [f"{BASE}/diary/{seed.ids['bob_diary']}", f"{BASE}/devotion/{seed.ids['bob_response']}", f"{BASE}/diary/{seed.ids['response_day2']}"]:
            missing = await client.get(path)
            assert missing.status_code == 404
            assert missing.json()["error_code"] == JournalErrorCode.TIMELINE_RECORD_NOT_FOUND


@pytest.mark.asyncio
async def test_deleted_and_redated_diaries_leave_their_old_place(monkeypatch, db_session) -> None:
    seed = await _seed(db_session)
    diaries = DiaryRepository(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, _):
        await diaries.delete_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day2_listen"])
        await diaries.update_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day2_late"], title="Evening", body="Moved", entry_date=DAY_3)

        items = (await client.get(BASE)).json()["items"]
        assert [(item["id"], item["date"]) for item in items[:2]] == [
            (str(seed.ids["diary_day2_late"]), str(DAY_3)),
            (str(seed.ids["response_day2"]), str(DAY_2)),
        ]
        assert str(seed.ids["diary_day2_listen"]) not in {item["id"] for item in items}
        assert (await client.get(f"{BASE}/diary/{seed.ids['diary_day2_listen']}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "params", "status_code"),
    [
        ("", {"source": "prayer"}, 422),
        ("", {"date": "yesterday"}, 422),
        ("", {"q": "x" * 201}, 422),
        ("", {"page_size": 101}, 422),
        ("/dates", {"from": "2198-03-01"}, 422),
        ("/dates", {"from": "2198-03-02", "to": "2198-03-01"}, 400),
        ("/dates", {"from": "2198-01-01", "to": "2199-01-02"}, 400),
        ("/prayer/00000000-0000-0000-0000-000000000000", {}, 422),
    ],
)
async def test_invalid_requests_are_rejected(monkeypatch, db_session, path: str, params: dict, status_code: int) -> None:
    seed = await _seed(db_session)
    async with _client(monkeypatch, db_session, seed) as (client, _):
        result = await client.get(f"{BASE}{path}", params=params)
        assert result.status_code == status_code
        if status_code == 400:
            assert result.json()["error_code"] == JournalErrorCode.TIMELINE_DATE_RANGE_INVALID
