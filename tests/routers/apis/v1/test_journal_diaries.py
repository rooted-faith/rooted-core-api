"""Authenticated HTTP contract and two-user isolation tests for /api/v1/journal/diaries."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from dependency_injector import providers
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from portal.application.auth.results import HeaderInfo
from portal.application.journal.diary_service import DiaryService
from portal.container import Container
from portal.domain.journal.constants import JournalErrorCode
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.request_context import RequestContext
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import journal_diaries as journal_diaries_router_module
from portal.routers.apis.v1.journal_diaries import router
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, BOB_AUTH_ID, StubDiaryRepository, StubEndUserRepository


def _make_client(monkeypatch, now_utc: datetime | None = None):
    clock = [now_utc or datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)]
    repo = StubDiaryRepository(clock)
    service = DiaryService(diary_repository=repo, end_user_repository=StubEndUserRepository(), now_provider=lambda: clock[0])
    current_user: list[UserContext | None] = [None]

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.journal_diaries"])
    container.diary_service.override(providers.Object(service))

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def _handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    @app.middleware("http")
    async def _inject_contexts(request: Request, call_next):
        tz = request.headers.get("X-Timezone")
        monkeypatch.setattr(journal_diaries_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone=tz)))
        monkeypatch.setattr(journal_diaries_router_module, "get_user_context", lambda: current_user[0])
        return await call_next(request)

    app.include_router(router, prefix="/api/v1/journal")

    def set_actor(auth_user_id: UUID | None) -> None:
        current_user[0] = UserContext(user_id=auth_user_id) if auth_user_id is not None else None

    return TestClient(app), container, clock, set_actor


def test_journal_diary_routes_require_authentication():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    route_map = {(route.path, tuple(sorted(route.methods))): route for route in routes}

    expected = [
        ("/diaries", ("POST",)),
        ("/diaries", ("GET",)),
        ("/diaries/{diary_id}", ("GET",)),
        ("/diaries/{diary_id}", ("PATCH",)),
        ("/diaries/{diary_id}", ("DELETE",)),
    ]
    for key in expected:
        assert key in route_map, f"Missing route {key}"
        auth_config = route_map[key].endpoint.__auth_config__
        assert auth_config.require_auth is True
        assert auth_config.optional_auth is False


def test_unauthenticated_requests_return_401(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(None)
        assert client.get("/api/v1/journal/diaries").status_code == 401
        assert client.post("/api/v1/journal/diaries", json={"title": "A", "body": "B"}, headers={"X-Timezone": "UTC"}).status_code == 401
    finally:
        container.diary_service.reset_override()
        container.unwire()


def test_diary_crud_local_date_validation_and_camelcase_responses(monkeypatch):
    client, container, clock, set_actor = _make_client(monkeypatch, datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))
    try:
        set_actor(ALICE_AUTH_ID)
        tz_headers = {"X-Timezone": "America/Toronto"}

        # Missing timezone rejected
        missing_tz = client.post("/api/v1/journal/diaries", json={"title": "Morning", "body": "Quiet prayer"})
        assert missing_tz.status_code == 400
        assert missing_tz.json()["error_code"] == JournalErrorCode.INVALID_TIME_ZONE

        # Unknown field rejected with 422
        extra_field = client.post("/api/v1/journal/diaries", json={"title": "Morning", "body": "Body", "category": "reflection"}, headers=tz_headers)
        assert extra_field.status_code == 422

        # Future local date rejected (2026-09-09T02:00Z is 2026-09-08 in Toronto)
        future_resp = client.post("/api/v1/journal/diaries", json={"title": "Tomorrow", "body": "Body", "date": "2026-09-09"}, headers=tz_headers)
        assert future_resp.status_code == 400
        assert future_resp.json()["error_code"] == JournalErrorCode.DIARY_DATE_IN_FUTURE

        # Blank title rejected without deriving from body
        blank_title = client.post("/api/v1/journal/diaries", json={"title": "   ", "body": "First line"}, headers=tz_headers)
        assert blank_title.status_code == 400
        assert blank_title.json()["error_code"] == JournalErrorCode.DIARY_TITLE_REQUIRED

        # Create for default local today (2026-09-08)
        created_resp = client.post("/api/v1/journal/diaries", json={"title": "  Evening thanks  ", "body": "  Peaceful day.  "}, headers=tz_headers)
        assert created_resp.status_code == 201
        created = created_resp.json()
        assert created["date"] == "2026-09-08"
        assert created["title"] == "Evening thanks"
        assert created["body"] == "Peaceful day."
        assert "createdAt" in created
        assert "updatedAt" in created
        diary_id = created["id"]

        # Create a past entry for yesterday (2026-09-07)
        clock[0] += timedelta(minutes=10)
        past_resp = client.post("/api/v1/journal/diaries", json={"title": "Yesterday", "body": "Walked slowly.", "date": "2026-09-07"}, headers=tz_headers)
        assert past_resp.status_code == 201
        assert past_resp.json()["date"] == "2026-09-07"

        # List returns camelCase pagination, newest record date first
        list_resp = client.get("/api/v1/journal/diaries", params={"page": 0, "page_size": 10})
        assert list_resp.status_code == 200
        page = list_resp.json()
        assert page["page"] == 0
        assert page["pageSize"] == 10
        assert page["total"] == 2
        assert page["totalPages"] == 1
        assert [item["date"] for item in page["items"]] == ["2026-09-08", "2026-09-07"]

        # Edit yesterday's entry on a later day — keeps original date and createdAt, updates updatedAt
        clock[0] = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
        past_id = past_resp.json()["id"]
        patch_resp = client.patch(f"/api/v1/journal/diaries/{past_id}", json={"body": "Corrected reflection."})
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["id"] == past_id
        assert patched["date"] == "2026-09-07"
        assert patched["body"] == "Corrected reflection."
        assert patched["createdAt"] == past_resp.json()["createdAt"]
        assert patched["updatedAt"] != past_resp.json()["updatedAt"]

        # Empty patch rejected
        empty_patch = client.patch(f"/api/v1/journal/diaries/{diary_id}", json={})
        assert empty_patch.status_code == 400
        assert empty_patch.json()["error_code"] == JournalErrorCode.DIARY_UPDATE_EMPTY

        # Null date rejected with 422
        null_date_patch = client.patch(f"/api/v1/journal/diaries/{diary_id}", json={"date": None})
        assert null_date_patch.status_code == 422

        # Delete entry
        delete_resp = client.delete(f"/api/v1/journal/diaries/{past_id}")
        assert delete_resp.status_code == 204
        assert client.get(f"/api/v1/journal/diaries/{past_id}").status_code == 404
    finally:
        container.diary_service.reset_override()
        container.unwire()


def test_two_user_isolation_blocks_guessed_ids(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)
        alice_id = client.post(
            "/api/v1/journal/diaries", json={"title": "Alice private", "body": "Only for Alice", "date": str(date(2026, 9, 8))}, headers={"X-Timezone": "UTC"}
        ).json()["id"]

        # Bob sees empty list and 404 on guessed ID for read, edit, delete
        set_actor(BOB_AUTH_ID)
        assert client.get("/api/v1/journal/diaries").json()["items"] == []

        bob_get = client.get(f"/api/v1/journal/diaries/{alice_id}")
        assert bob_get.status_code == 404
        assert bob_get.json()["error_code"] == JournalErrorCode.DIARY_NOT_FOUND

        bob_patch = client.patch(f"/api/v1/journal/diaries/{alice_id}", json={"title": "Tampered"})
        assert bob_patch.status_code == 404
        assert bob_patch.json()["error_code"] == JournalErrorCode.DIARY_NOT_FOUND

        bob_delete = client.delete(f"/api/v1/journal/diaries/{alice_id}")
        assert bob_delete.status_code == 404
        assert bob_delete.json()["error_code"] == JournalErrorCode.DIARY_NOT_FOUND

        # Alice's entry is untouched
        set_actor(ALICE_AUTH_ID)
        alice_get = client.get(f"/api/v1/journal/diaries/{alice_id}")
        assert alice_get.status_code == 200
        assert alice_get.json()["title"] == "Alice private"
    finally:
        container.diary_service.reset_override()
        container.unwire()
