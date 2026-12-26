from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from portal.application.auth.results import HeaderInfo
from portal.application.devotion.devotion_service import DevotionService
from portal.application.devotion.results import EncounterResult, RhythmResult
from portal.domain.app.entities import EndUser
from portal.domain.bible.entities import BibleChapter, BibleVerse
from portal.domain.devotion.constants import DevotionErrorCode
from portal.domain.devotion.entities import AnonymousDailyLesson, DailyLesson, LessonNote, Passage, ScheduledDailyLesson
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.request_context import RequestContext
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import devotion as devotion_router_module
from portal.routers.apis.v1.devotion import get_daily_lesson, get_lesson_note, get_rhythm, get_today_daily_lesson, record_encounter, router, upsert_lesson_note
from portal.serializers.apis.v1.devotion import EncounterRequest, LessonNoteUpsertRequest
from tests.application.devotion.test_devotion_service import StubBibleService, StubDevotionRepository, StubEndUserRepository

VERSE = BibleVerse(passage_id="JHN.3.16", verse=16, lines=[{"type": "line", "style": "p", "fragments": [{"type": "text", "text": "Verse text"}]}])
NOTE_ID = UUID("55555555-5555-5555-5555-555555555555")
NOTE_TIMESTAMP = datetime(2026, 9, 8, 12, 0, tzinfo=timezone.utc)


class StubDevotionService:
    async def get_daily_lesson(self, lesson_date, locale_id, locale_code, include_authored_sections, auth_user_id=None):
        assert locale_code == "en"
        if include_authored_sections:
            return DailyLesson(
                date=lesson_date,
                passage=Passage(start="JHN.3.16", end="JHN.3.16", ref="John 3:16", verses=[VERSE]),
                reflect=["Reflect"],
                apply="Apply",
                pray="Pray",
            )
        return AnonymousDailyLesson(date=lesson_date, passage=Passage(start="JHN.3.16", end="JHN.3.16", ref="John 3:16", verses=[VERSE]))

    async def record_encounter(self, *, auth_user_id, encounter_date, time_zone):
        assert time_zone == "America/Toronto"
        return EncounterResult(date=encounter_date, current_streak=5, longest_streak=12, welcome_back=False)

    async def get_rhythm(self, *, auth_user_id, reader_date):
        return RhythmResult(current_streak=5, longest_streak=12, completed_dates=[date(2026, 9, 7), reader_date])

    async def get_lesson_note(self, *, auth_user_id, note_date):
        return LessonNote(id=NOTE_ID, date=note_date, body="Saved note", reflects=["Saved answer"], created_at=NOTE_TIMESTAMP, updated_at=NOTE_TIMESTAMP)

    async def upsert_lesson_note(self, *, auth_user_id, command, time_zone, locale_id):
        assert time_zone == "America/Toronto"
        return LessonNote(
            id=NOTE_ID,
            date=command.date,
            body=command.body,
            reflects=[answer for answer in command.reflects if answer],
            created_at=NOTE_TIMESTAMP,
            updated_at=NOTE_TIMESTAMP,
        )


def stub_request_context(monkeypatch, user_context=None):
    monkeypatch.setattr(devotion_router_module, "get_resolved_locale_id", lambda: None)
    monkeypatch.setattr(devotion_router_module, "get_resolved_locale_code", lambda: "en")
    monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: None)
    monkeypatch.setattr(devotion_router_module, "get_user_context", lambda: user_context)


def test_devotion_today_route_is_available_as_get():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    assert any(route.path == "/today" and "GET" in route.methods for route in routes)
    assert any(route.path == "/lessons/{date}" and "GET" in route.methods for route in routes)
    for route in routes:
        if route.path not in {"/today", "/lessons/{date}"}:
            continue
        auth_config = route.endpoint.__auth_config__
        assert auth_config.require_auth is False
        assert auth_config.optional_auth is True


def test_encounter_routes_require_authentication():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    encounter_route = next(route for route in routes if route.path == "/encounters")
    rhythm_route = next(route for route in routes if route.path == "/rhythm")

    assert encounter_route.methods == {"POST"}
    assert rhythm_route.methods == {"GET"}
    assert encounter_route.endpoint.__auth_config__.require_auth is True
    assert rhythm_route.endpoint.__auth_config__.require_auth is True


def test_lesson_note_routes_require_authentication_and_expose_no_delete():
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    note_put = next(route for route in routes if route.path == "/notes")
    note_get = next(route for route in routes if route.path == "/notes/{date}")

    assert note_put.methods == {"PUT"}
    assert note_put.endpoint.__auth_config__.require_auth is True
    assert note_get.methods == {"GET"}
    assert note_get.endpoint.__auth_config__.require_auth is True
    assert not any("DELETE" in route.methods and route.path.startswith("/notes") for route in routes)


@pytest.mark.asyncio
async def test_anonymous_today_response_omits_authored_sections(monkeypatch):
    stub_request_context(monkeypatch)

    response = await get_today_daily_lesson(date_=date(2026, 9, 8), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload["locked"] == ["reflect", "apply", "pray", "note"]
    assert not {"reflect", "apply", "pray", "note"} & payload.keys()
    assert "data" not in payload
    assert payload["passage"]["verses"] == [
        {
            "passageId": "JHN.3.16",
            "verse": 16,
            "verseEnd": None,
            "lines": [{"type": "line", "style": "p", "fragments": [{"type": "text", "text": "Verse text"}]}],
        }
    ]


@pytest.mark.asyncio
async def test_signed_in_today_response_includes_authored_sections(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))

    response = await get_today_daily_lesson(date_=date(2026, 9, 8), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload["locked"] == []
    assert payload["reflect"] == ["Reflect"]
    assert payload["apply"] == "Apply"
    assert payload["pray"] == "Pray"


@pytest.mark.asyncio
async def test_past_date_uses_same_anonymous_gating(monkeypatch):
    stub_request_context(monkeypatch)

    response = await get_daily_lesson(date_=date(2026, 9, 7), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload["date"] == "2026-09-07"
    assert payload["locked"] == ["reflect", "apply", "pray", "note"]
    assert not {"reflect", "apply", "pray"} & payload.keys()


@pytest.mark.asyncio
async def test_past_date_uses_same_signed_in_gating(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))

    response = await get_daily_lesson(date_=date(2026, 9, 7), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload["date"] == "2026-09-07"
    assert payload["locked"] == []
    assert payload["reflect"] == ["Reflect"]
    assert payload["apply"] == "Apply"
    assert payload["pray"] == "Pray"


@pytest.mark.asyncio
async def test_unaccepted_default_locale_is_not_used_as_translation_fallback(monkeypatch):
    captured = {}

    class CapturingService(StubDevotionService):
        async def get_daily_lesson(self, lesson_date, locale_id, locale_code, include_authored_sections, auth_user_id=None):
            captured.update(locale_id=locale_id, locale_code=locale_code)
            return await super().get_daily_lesson(lesson_date, locale_id, "en", include_authored_sections, auth_user_id)

    monkeypatch.setattr(devotion_router_module, "get_resolved_locale_id", lambda: object())
    monkeypatch.setattr(devotion_router_module, "get_resolved_locale_code", lambda: "en")
    monkeypatch.setattr(
        devotion_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(), locale_candidates=["fr"], resolved_locale_code="en")
    )

    monkeypatch.setattr(devotion_router_module, "get_user_context", lambda: None)

    await get_today_daily_lesson(date_=date(2026, 9, 8), devotion_service=CapturingService())

    assert captured == {"locale_id": None, "locale_code": None}


@pytest.mark.asyncio
async def test_record_encounter_response_uses_camel_case_without_data_wrapper(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))
    monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone="America/Toronto")))

    response = await record_encounter(request=EncounterRequest(date=date(2026, 9, 8)), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload == {"date": "2026-09-08", "currentStreak": 5, "longestStreak": 12, "welcomeBack": False, "message": "今日已與主相遇"}


@pytest.mark.asyncio
async def test_get_rhythm_response_uses_camel_case_without_data_wrapper(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))

    response = await get_rhythm(date_=date(2026, 9, 8), devotion_service=StubDevotionService())
    payload = response.model_dump(mode="json", by_alias=True)

    assert payload == {"currentStreak": 5, "longestStreak": 12, "completedDates": ["2026-09-07", "2026-09-08"]}


@pytest.mark.asyncio
async def test_upsert_lesson_note_uses_the_timezone_header_and_returns_the_single_field_response(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))
    monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone="America/Toronto")))

    response = await upsert_lesson_note(
        request=LessonNoteUpsertRequest(date=date(2026, 9, 8), body="My note", reflects=["My answer"]), devotion_service=StubDevotionService()
    )

    assert response.model_dump(mode="json", by_alias=True) == {
        "id": str(NOTE_ID),
        "date": "2026-09-08",
        "body": "My note",
        "reflects": ["My answer"],
        "answers": [],
        "createdAt": "2026-09-08T12:00:00Z",
        "updatedAt": "2026-09-08T12:00:00Z",
    }


@pytest.mark.asyncio
async def test_get_lesson_note_returns_camel_case_response(monkeypatch):
    stub_request_context(monkeypatch, UserContext(user_id="11111111-1111-1111-1111-111111111111"))

    response = await get_lesson_note(date_=date(2026, 9, 8), devotion_service=StubDevotionService())

    assert response.model_dump(mode="json", by_alias=True) == {
        "id": str(NOTE_ID),
        "date": "2026-09-08",
        "body": "Saved note",
        "reflects": ["Saved answer"],
        "answers": [],
        "createdAt": "2026-09-08T12:00:00Z",
        "updatedAt": "2026-09-08T12:00:00Z",
    }


def _build_devotion_http_client(monkeypatch, service: DevotionService, current_user: list[UserContext | None]):
    from dependency_injector import providers
    from fastapi import Request

    from portal.container import Container
    from portal.exceptions.api_error_response import api_exception_response

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.devotion"])
    container.devotion_service.override(providers.Object(service))

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    @app.middleware("http")
    async def inject_contexts(request, call_next):
        tz = request.headers.get("X-Timezone")
        monkeypatch.setattr(devotion_router_module, "get_resolved_locale_id", lambda: None)
        monkeypatch.setattr(devotion_router_module, "get_resolved_locale_code", lambda: "en")
        monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: RequestContext(headers=HeaderInfo(time_zone=tz)))
        monkeypatch.setattr(devotion_router_module, "get_user_context", lambda: current_user[0])
        return await call_next(request)

    app.include_router(router, prefix="/api/v1/devotion")
    return TestClient(app), container


def test_http_daily_response_contract_ownership_timezone_and_no_delete(monkeypatch):
    alice_auth = uuid4()
    bob_auth = uuid4()
    alice = EndUser(id=uuid4(), auth_user_id=alice_auth)
    bob = EndUser(id=uuid4(), auth_user_id=bob_auth)
    book_id = uuid4()
    clock = [datetime(2026, 9, 10, 3, 59, tzinfo=timezone.utc)]  # 23:59 on 2026-09-09 in America/Toronto
    lesson_source = ScheduledDailyLesson(
        date=date(2026, 9, 9), passage_start="JHN.3.16", passage_end="JHN.3.16", book_id=book_id, reflect=["Prompt"], apply="Apply", pray="Pray"
    )
    chapter = BibleChapter(
        bible_version_id=uuid4(), youversion_bible_id="111", bible_title="NIV", book_id=book_id, book_code="JHN", book_name="John", chapter=3, verses=[VERSE]
    )
    repository = StubDevotionRepository(lesson=lesson_source)
    service = DevotionService(
        repository,
        StubEndUserRepository(by_auth_user_id={alice_auth: alice, bob_auth: bob}),
        now_provider=lambda: clock[0],
        bible_service=StubBibleService(chapters={(book_id, 3): chapter}),
    )
    current_user: list[UserContext | None] = [None]
    client, container = _build_devotion_http_client(monkeypatch, service, current_user)
    try:
        # Anonymous caller cannot read or write notes.
        assert client.get("/api/v1/devotion/notes/2026-09-09").status_code == 401
        assert (
            client.put(
                "/api/v1/devotion/notes", json={"date": "2026-09-09", "body": None, "reflects": ["Hi"]}, headers={"X-Timezone": "America/Toronto"}
            ).status_code
            == 401
        )

        # Alice signs in. Unknown extra fields are rejected with 422.
        current_user[0] = UserContext(user_id=alice_auth)
        assert (
            client.put(
                "/api/v1/devotion/notes",
                json={"date": "2026-09-09", "body": None, "reflects": ["Hi"], "unexpected": True},
                headers={"X-Timezone": "America/Toronto"},
            ).status_code
            == 422
        )

        # Missing/invalid timezone rejected.
        missing_tz = client.put("/api/v1/devotion/notes", json={"date": "2026-09-09", "body": None, "reflects": ["Hi"]})
        assert missing_tz.status_code == 400
        assert missing_tz.json()["error_code"] == DevotionErrorCode.INVALID_TIME_ZONE

        # Alice saves twice on 2026-09-09 (notes optional, reflects required): one canonical record updated in place.
        first = client.put(
            "/api/v1/devotion/notes", json={"date": "2026-09-09", "body": None, "reflects": ["First answer"]}, headers={"X-Timezone": "America/Toronto"}
        )
        assert first.status_code == 200
        assert first.json()["body"] is None
        assert first.json()["reflects"] == ["First answer"]

        second = client.put(
            "/api/v1/devotion/notes",
            json={"date": "2026-09-09", "body": "Optional note", "reflects": ["Final answer"]},
            headers={"X-Timezone": "America/Toronto"},
        )
        assert second.status_code == 200
        assert second.json()["id"] == first.json()["id"]
        assert second.json()["body"] == "Optional note"
        assert second.json()["reflects"] == ["Final answer"]

        # Incomplete/blank reflects are rejected and do not delete the saved response.
        incomplete = client.put(
            "/api/v1/devotion/notes", json={"date": "2026-09-09", "body": "Note", "reflects": ["   "]}, headers={"X-Timezone": "America/Toronto"}
        )
        assert incomplete.status_code == 400
        assert incomplete.json()["error_code"] == DevotionErrorCode.LESSON_NOTE_REFLECTS_INCOMPLETE

        # Today and direct note endpoint return the exact same canonical record.
        direct_read = client.get("/api/v1/devotion/notes/2026-09-09")
        today_read = client.get("/api/v1/devotion/today", params={"date": "2026-09-09"})
        assert direct_read.status_code == 200
        assert today_read.status_code == 200
        assert direct_read.json() == second.json()
        assert today_read.json()["note"] == second.json()

        # Individual delete paths are not exposed (405 Method Not Allowed) and leave data intact.
        assert client.delete("/api/v1/devotion/notes").status_code == 405
        assert client.delete("/api/v1/devotion/notes/2026-09-09").status_code == 405
        assert client.get("/api/v1/devotion/notes/2026-09-09").json() == second.json()

        # Bob cannot read Alice's response and his own write does not affect Alice.
        current_user[0] = UserContext(user_id=bob_auth)
        bob_missing = client.get("/api/v1/devotion/notes/2026-09-09")
        assert bob_missing.status_code == 404
        assert bob_missing.json()["error_code"] == DevotionErrorCode.LESSON_NOTE_NOT_FOUND
        assert client.get("/api/v1/devotion/today", params={"date": "2026-09-09"}).json()["note"] is None

        bob_saved = client.put(
            "/api/v1/devotion/notes", json={"date": "2026-09-09", "body": None, "reflects": ["Bob's answer"]}, headers={"X-Timezone": "America/Toronto"}
        )
        assert bob_saved.status_code == 200
        assert bob_saved.json()["id"] != second.json()["id"]

        # Clock crosses midnight into 2026-09-10: Alice can still read 2026-09-09, cannot edit it.
        current_user[0] = UserContext(user_id=alice_auth)
        clock[0] = datetime(2026, 9, 10, 4, 1, tzinfo=timezone.utc)
        assert client.get("/api/v1/devotion/notes/2026-09-09").json() == second.json()
        after_midnight = client.put(
            "/api/v1/devotion/notes", json={"date": "2026-09-09", "body": "Too late", "reflects": ["Too late"]}, headers={"X-Timezone": "America/Toronto"}
        )
        assert after_midnight.status_code == 400
        assert after_midnight.json()["error_code"] == DevotionErrorCode.LESSON_NOTE_DATE_NOT_TODAY
        assert client.get("/api/v1/devotion/notes/2026-09-09").json() == second.json()
    finally:
        container.unwire()
