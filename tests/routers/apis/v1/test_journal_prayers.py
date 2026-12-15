"""Authenticated HTTP contract and two-user isolation tests for /api/v1/journal/prayers."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from dependency_injector import providers
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from portal.application.auth.results import HeaderInfo
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.container import Container
from portal.domain.journal.constants import JournalErrorCode
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.request_context import RequestContext
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import journal_prayers as journal_prayers_router_module
from portal.routers.apis.v1.journal_prayers import router
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, BOB_AUTH_ID, StubEndUserRepository
from tests.application.journal.test_personal_prayer_service import StubPersonalPrayerRepository

BASE = "/api/v1/journal/prayers"
TZ_HEADERS = {"X-Timezone": "America/Toronto"}


def _make_client(monkeypatch, now_utc: datetime | None = None):
    clock = [now_utc or datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)]
    service = PersonalPrayerService(
        prayer_repository=StubPersonalPrayerRepository(clock), end_user_repository=StubEndUserRepository(), now_provider=lambda: clock[0]
    )
    current_user: list[UserContext | None] = [None]

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.journal_prayers"])
    container.personal_prayer_service.override(providers.Object(service))

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def _handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    @app.middleware("http")
    async def _inject_contexts(request: Request, call_next):
        tz = request.headers.get("X-Timezone")
        monkeypatch.setattr(journal_prayers_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone=tz)))
        monkeypatch.setattr(journal_prayers_router_module, "get_user_context", lambda: current_user[0])
        return await call_next(request)

    app.include_router(router, prefix="/api/v1/journal")

    def set_actor(auth_user_id: UUID | None) -> None:
        current_user[0] = UserContext(user_id=auth_user_id) if auth_user_id is not None else None

    return TestClient(app), container, clock, set_actor


def _close(container: Container) -> None:
    container.personal_prayer_service.reset_override()
    container.unwire()


def test_journal_prayer_routes_require_authentication():
    route_map = {(route.path, tuple(sorted(route.methods))): route for route in router.routes if isinstance(route, APIRoute)}

    expected = [
        ("/prayers", ("POST",)),
        ("/prayers", ("GET",)),
        ("/prayers/{prayer_id}", ("GET",)),
        ("/prayers/{prayer_id}", ("DELETE",)),
        ("/prayers/{prayer_id}/status", ("PUT",)),
        ("/prayers/{prayer_id}/archive", ("POST",)),
        ("/prayers/{prayer_id}/restore", ("POST",)),
        ("/prayers/{prayer_id}/followups", ("POST",)),
        ("/prayers/{prayer_id}/followups/{followup_id}", ("PATCH",)),
        ("/prayers/{prayer_id}/followups/{followup_id}", ("DELETE",)),
    ]
    assert set(route_map) == set(expected)
    for key in expected:
        auth_config = route_map[key].endpoint.__auth_config__
        assert auth_config.require_auth is True
        assert auth_config.optional_auth is False


def test_unauthenticated_requests_return_401(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(None)
        assert client.get(BASE).status_code == 401
        assert client.post(BASE, json={"title": "A", "body": "B"}, headers=TZ_HEADERS).status_code == 401
    finally:
        _close(container)


def test_create_validates_original_and_local_date(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)

        missing_tz = client.post(BASE, json={"title": "Family peace", "body": "Peace"})
        assert missing_tz.status_code == 400
        assert missing_tz.json()["error_code"] == JournalErrorCode.INVALID_TIME_ZONE

        assert client.post(BASE, json={"title": "Family peace"}, headers=TZ_HEADERS).status_code == 422
        assert client.post(BASE, json={"title": "A", "body": "B", "status": "answered"}, headers=TZ_HEADERS).status_code == 422
        assert client.post(BASE, json={"title": "x" * 201, "body": "B"}, headers=TZ_HEADERS).status_code == 422

        blank = client.post(BASE, json={"title": "  ", "body": "Peace"}, headers=TZ_HEADERS)
        assert blank.status_code == 400
        assert blank.json()["error_code"] == JournalErrorCode.PRAYER_TITLE_REQUIRED

        created = client.post(BASE, json={"title": " Family peace ", "body": " Lord, bring peace. "}, headers=TZ_HEADERS)
        assert created.status_code == 201
        body = created.json()
        assert body["title"] == "Family peace"
        assert body["body"] == "Lord, bring peace."
        assert body["status"] == "ongoing"
        assert body["date"] == "2026-09-08"
        assert body["events"] == []
        assert {"createdAt", "updatedAt"} <= body.keys()
    finally:
        _close(container)


def test_family_peace_example_keeps_original_and_creation_history(monkeypatch):
    client, container, clock, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)
        prayer = client.post(BASE, json={"title": "Family peace", "body": "Lord, bring peace."}, headers=TZ_HEADERS).json()
        prayer_id = prayer["id"]

        clock[0] += timedelta(days=2)
        first = client.post(f"{BASE}/{prayer_id}/followups", json={"body": "We talked calmly."}, headers=TZ_HEADERS)
        assert first.status_code == 201
        assert first.json()["kind"] == "followup"
        assert first.json()["date"] == "2026-09-10"

        clock[0] += timedelta(days=1)
        update = client.post(f"{BASE}/{prayer_id}/followups", json={"body": "Argued agian."}, headers=TZ_HEADERS).json()

        missing_tz = client.post(f"{BASE}/{prayer_id}/followups", json={"body": "No zone"})
        assert missing_tz.status_code == 400
        assert missing_tz.json()["error_code"] == JournalErrorCode.INVALID_TIME_ZONE

        corrected = client.patch(f"{BASE}/{prayer_id}/followups/{update['id']}", json={"body": "Argued again."})
        assert corrected.status_code == 200
        assert corrected.json()["id"] == update["id"]
        assert corrected.json()["body"] == "Argued again."
        assert corrected.json()["date"] == update["date"]

        blank = client.patch(f"{BASE}/{prayer_id}/followups/{update['id']}", json={"body": "  "})
        assert blank.status_code == 400
        assert blank.json()["error_code"] == JournalErrorCode.PRAYER_FOLLOWUP_BODY_REQUIRED

        detail = client.get(f"{BASE}/{prayer_id}").json()
        assert [event["id"] for event in detail["events"]] == [update["id"], first.json()["id"]]

        assert client.delete(f"{BASE}/{prayer_id}/followups/{update['id']}").status_code == 204
        gone = client.delete(f"{BASE}/{prayer_id}/followups/{update['id']}")
        assert gone.status_code == 404
        assert gone.json()["error_code"] == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND

        detail = client.get(f"{BASE}/{prayer_id}").json()
        assert (detail["id"], detail["title"], detail["body"], detail["date"], detail["createdAt"]) == (
            prayer["id"],
            prayer["title"],
            prayer["body"],
            prayer["date"],
            prayer["createdAt"],
        )
        assert [event["body"] for event in detail["events"]] == ["We talked calmly."]

        page = client.get(BASE, params={"page": 0, "page_size": 20}).json()
        assert (page["page"], page["pageSize"], page["total"], page["totalPages"]) == (0, 20, 1, 1)
        [item] = page["items"]
        assert item["followupCount"] == 1
        assert item["latestEvent"]["body"] == "We talked calmly."
        assert item["lastActivityAt"] == first.json()["createdAt"]
    finally:
        _close(container)


def test_another_user_is_refused_every_prayer_operation(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)
        prayer_id = client.post(BASE, json={"title": "Family peace", "body": "Peace"}, headers=TZ_HEADERS).json()["id"]
        followup_id = client.post(f"{BASE}/{prayer_id}/followups", json={"body": "Mine"}, headers=TZ_HEADERS).json()["id"]

        set_actor(BOB_AUTH_ID)
        read = client.get(f"{BASE}/{prayer_id}")
        assert read.status_code == 404
        assert read.json()["error_code"] == JournalErrorCode.PRAYER_NOT_FOUND
        assert client.get(BASE).json()["total"] == 0

        add = client.post(f"{BASE}/{prayer_id}/followups", json={"body": "Intrude"}, headers=TZ_HEADERS)
        assert add.status_code == 404
        assert add.json()["error_code"] == JournalErrorCode.PRAYER_NOT_FOUND
        assert client.patch(f"{BASE}/{prayer_id}/followups/{followup_id}", json={"body": "X"}).status_code == 404
        assert client.delete(f"{BASE}/{prayer_id}/followups/{followup_id}").status_code == 404
        assert client.get(f"{BASE}/{uuid4()}").status_code == 404
        for refused in (
            client.put(f"{BASE}/{prayer_id}/status", json={"status": "answered"}, headers=TZ_HEADERS),
            client.post(f"{BASE}/{prayer_id}/archive", headers=TZ_HEADERS),
            client.post(f"{BASE}/{prayer_id}/restore", headers=TZ_HEADERS),
            client.delete(f"{BASE}/{prayer_id}"),
        ):
            assert refused.status_code == 404
            assert refused.json()["error_code"] == JournalErrorCode.PRAYER_NOT_FOUND

        set_actor(ALICE_AUTH_ID)
        [event] = client.get(f"{BASE}/{prayer_id}").json()["events"]
        assert (event["id"], event["body"]) == (followup_id, "Mine")
    finally:
        _close(container)


def test_status_history_archive_and_restore_over_http(monkeypatch):
    client, container, clock, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)
        prayer = client.post(BASE, json={"title": "Family peace", "body": "Peace"}, headers=TZ_HEADERS).json()
        url = f"{BASE}/{prayer['id']}"
        assert prayer["archivedAt"] is None

        assert client.put(f"{url}/status", json={"status": "archived"}, headers=TZ_HEADERS).status_code == 422
        assert client.put(f"{url}/status", json={"status": "answered", "date": "2026-09-01"}, headers=TZ_HEADERS).status_code == 422
        assert client.put(f"{url}/status", json={"status": "answered", "body": "x" * 20_001}, headers=TZ_HEADERS).status_code == 422
        missing_tz = client.put(f"{url}/status", json={"status": "answered"})
        assert missing_tz.status_code == 400
        assert missing_tz.json()["error_code"] == JournalErrorCode.INVALID_TIME_ZONE

        clock[0] += timedelta(days=2)
        answered = client.put(f"{url}/status", json={"status": "answered", "body": "We made peace."}, headers=TZ_HEADERS)
        assert answered.status_code == 200
        assert answered.json()["status"] == "answered"
        [event] = answered.json()["events"]
        assert (event["kind"], event["fromStatus"], event["toStatus"], event["body"], event["date"]) == (
            "status_change",
            "ongoing",
            "answered",
            "We made peace.",
            "2026-09-10",
        )
        assert client.patch(f"{url}/followups/{event['id']}", json={"body": "Rewritten"}).status_code == 404
        assert client.delete(f"{url}/followups/{event['id']}").status_code == 404

        clock[0] += timedelta(days=1)
        reopened = client.put(f"{url}/status", json={"status": "ongoing"}, headers=TZ_HEADERS).json()
        assert [(item["fromStatus"], item["toStatus"], item["body"]) for item in reopened["events"]] == [
            ("answered", "ongoing", None),
            ("ongoing", "answered", "We made peace."),
        ]

        clock[0] += timedelta(days=1)
        followup = client.post(f"{url}/followups", json={"body": "Update"}, headers=TZ_HEADERS).json()
        clock[0] += timedelta(days=1)
        assert client.post(f"{url}/archive").json()["error_code"] == JournalErrorCode.INVALID_TIME_ZONE
        archived = client.post(f"{url}/archive", headers=TZ_HEADERS)
        assert archived.status_code == 200
        assert archived.json()["status"] == "ongoing"
        assert archived.json()["archivedAt"] is not None
        assert archived.json()["events"][0]["kind"] == "archive"
        for refused in (
            client.post(f"{url}/followups", json={"body": "X"}, headers=TZ_HEADERS),
            client.patch(f"{url}/followups/{followup['id']}", json={"body": "X"}),
            client.delete(f"{url}/followups/{followup['id']}"),
            client.put(f"{url}/status", json={"status": "answered"}, headers=TZ_HEADERS),
        ):
            assert refused.status_code == 409
            assert refused.json()["error_code"] == JournalErrorCode.PRAYER_ARCHIVED
        assert client.get(url).json() == archived.json()

        restored = client.post(f"{url}/restore", headers=TZ_HEADERS)
        assert restored.status_code == 200
        assert (restored.json()["status"], restored.json()["archivedAt"]) == ("ongoing", None)
        assert len(restored.json()["events"]) == 5
        assert client.post(f"{url}/followups", json={"body": "Again"}, headers=TZ_HEADERS).status_code == 201

        client.post(f"{url}/archive", headers=TZ_HEADERS)
        assert client.delete(url).status_code == 204
        assert client.get(url).status_code == 404
        gone = client.delete(url)
        assert gone.status_code == 404
        assert gone.json()["error_code"] == JournalErrorCode.PRAYER_NOT_FOUND
    finally:
        _close(container)


def test_list_status_filter_defaults_to_ongoing(monkeypatch):
    client, container, _, set_actor = _make_client(monkeypatch)
    try:
        set_actor(ALICE_AUTH_ID)
        ids = {title: client.post(BASE, json={"title": title, "body": "B"}, headers=TZ_HEADERS).json()["id"] for title in ("open", "done", "away")}
        client.put(f"{BASE}/{ids['done']}/status", json={"status": "answered"}, headers=TZ_HEADERS)
        client.post(f"{BASE}/{ids['away']}/archive", headers=TZ_HEADERS)

        def titles(**params) -> set[str]:
            return {item["title"] for item in client.get(BASE, params=params).json()["items"]}

        assert titles() == {"open"}
        assert titles(status="ongoing") == {"open"}
        assert titles(status="answered") == {"done"}
        assert titles(status="released") == set()
        assert titles(status="all") == {"open", "done"}
        assert titles(status="archived") == {"away"}
        assert client.get(BASE, params={"status": "unknown"}).status_code == 422
    finally:
        _close(container)
