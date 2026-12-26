"""Authenticated HTTP contract for /api/v1/journal/review, backed by real PostgreSQL repositories with two End users."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from dependency_injector import providers
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute

from portal.application.journal.review_service import JourneyReviewService
from portal.container import Container
from portal.domain.app.entities import UserPreferences
from portal.domain.journal.constants import PersonalPrayerStatus
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.app.end_user_repository import PreferencesRepository
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.infrastructure.persistence.repositories.journal.diary_repository import DiaryRepository
from portal.infrastructure.persistence.repositories.journal.personal_prayer_repository import PersonalPrayerRepository
from portal.infrastructure.persistence.repositories.journal.timeline_repository import JournalTimelineRepository
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import journal_review as journal_review_router_module
from portal.routers.apis.v1.journal_review import router
from tests.application.journal.test_diary_service import StubEndUserRepository
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture
from tests.infrastructure.persistence.db import skip_unless_prayer_lifecycle
from tests.infrastructure.persistence.repositories.journal.test_timeline_repository import DAY_1, DAY_2, DAY_3, LOCALE_CODE, _seed

ALICE_AUTH = UUID("aaaaaaaa-0000-0000-0000-000000000001")
BOB_AUTH = UUID("aaaaaaaa-0000-0000-0000-000000000002")
URL = "/api/v1/journal/review"


@asynccontextmanager
async def _client(monkeypatch, session, seed) -> AsyncIterator[tuple[httpx.AsyncClient, list]]:
    preferences = PreferencesRepository(session)
    await preferences.create_preferences(UserPreferences(id=uuid4(), user_id=seed.alice, display_name="Test", week_start="sunday"))
    await preferences.create_preferences(UserPreferences(id=uuid4(), user_id=seed.bob, display_name="Test", week_start="monday"))
    service = JourneyReviewService(
        timeline_repository=JournalTimelineRepository(session),
        prayer_repository=PersonalPrayerRepository(session),
        end_user_repository=StubEndUserRepository({ALICE_AUTH: seed.alice, BOB_AUTH: seed.bob}),
        preferences_repository=preferences,
    )
    container = Container()
    container.wire(modules=["portal.routers.apis.v1.journal_review"])
    container.journey_review_service.override(providers.Object(service))
    actor: list[UserContext | None] = [UserContext(user_id=ALICE_AUTH)]
    monkeypatch.setattr(journal_review_router_module, "get_user_context", lambda: actor[0])
    monkeypatch.setattr(journal_review_router_module, "get_resolved_locale_id", lambda: seed.locale_id)
    monkeypatch.setattr(journal_review_router_module, "get_resolved_locale_code", lambda: LOCALE_CODE)

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def _handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    app.include_router(router, prefix="/api/v1/journal")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, actor
    finally:
        container.journey_review_service.reset_override()


async def _get(client: httpx.AsyncClient, anchor: date, period: str = "week") -> dict:
    response = await client.get(URL, params={"period": period, "date": str(anchor)})
    assert response.status_code == 200, response.text
    return response.json()


def _ids(section: list[dict]) -> list[str]:
    return [item["id"] for item in section]


def test_review_is_one_authenticated_read_route() -> None:
    [route] = [route for route in router.routes if isinstance(route, APIRoute)]
    auth_config = route.endpoint.__auth_config__
    assert (route.path, route.methods) == ("/review", {"GET"})
    assert (auth_config.require_auth, auth_config.optional_auth) == (True, False)


@pytest.mark.asyncio
async def test_unauthenticated_request_returns_401(monkeypatch, rolled_back_db_session) -> None:
    seed = await _seed(rolled_back_db_session)
    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, actor):
        actor[0] = None
        assert (await client.get(URL, params={"date": str(DAY_1)})).status_code == 401


@pytest.mark.asyncio
async def test_week_returns_three_sections_with_full_content(monkeypatch, rolled_back_db_session) -> None:
    await skip_unless_prayer_lifecycle(rolled_back_db_session)
    seed = await _seed(rolled_back_db_session)
    prayers = PersonalPrayerRepository(rolled_back_db_session)
    prayer = await prayers.create(user_id=seed.alice, prayer_date=DAY_1 - timedelta(days=30), title="Family peace", body="Original")
    followup = await prayers.add_followup_for_user(user_id=seed.alice, prayer_id=prayer.id, event_date=DAY_2, body="We talked calmly.")
    await prayers.change_status_for_user(
        user_id=seed.alice,
        prayer_id=prayer.id,
        from_status=PersonalPrayerStatus.ONGOING,
        to_status=PersonalPrayerStatus.ANSWERED,
        event_date=DAY_3,
        body="We made peace.",
    )
    await prayers.archive_for_user(user_id=seed.alice, prayer_id=prayer.id, event_date=DAY_3)
    assert followup is not None

    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, _):
        body = await _get(client, DAY_2)

    # 2198-03-02 is a Friday.
    assert set(body) == {"period", "from", "to", "diaries", "devotionResponses", "prayerProgress"}
    assert (body["period"], body["from"], body["to"]) == ("week", "2198-02-25", "2198-03-03")
    assert _ids(body["diaries"]) == [str(seed.ids[key]) for key in ("diary_day2_late", "diary_day2_listen", "diary_day1_backdated", "diary_day1")]
    assert (body["diaries"][0]["title"], body["diaries"][0]["date"], body["diaries"][0]["body"]) == ("Evening", str(DAY_2), "100% grateful")

    assert _ids(body["devotionResponses"]) == [str(seed.ids["response_day2"]), str(seed.ids["response_day1"])]
    response = body["devotionResponses"][0]
    assert response["reflects"] == ["I will listen", "Call my sister"]
    assert response["reflectPrompts"] == ["What is God saying?", "How will you respond?"]
    assert response["passage"]["ref"] == "Johannes 3:16–3:18"

    transition, update = body["prayerProgress"]
    assert {key: transition[key] for key in ("kind", "date", "prayerId", "prayerTitle", "body", "fromStatus", "toStatus")} == {
        "kind": "status_change",
        "date": str(DAY_3),
        "prayerId": str(prayer.id),
        "prayerTitle": "Family peace",
        "body": "We made peace.",
        "fromStatus": "ongoing",
        "toStatus": "answered",
    }
    assert set(update) == {"kind", "id", "date", "prayerId", "prayerTitle", "body", "fromStatus", "toStatus", "createdAt", "updatedAt"}
    assert (update["kind"], update["id"], update["body"], update["toStatus"]) == ("followup", str(followup.id), "We talked calmly.", None)
    # Archive stays in the prayer's own history.
    assert [event.kind for event in await prayers.list_events_for_user(user_id=seed.alice, prayer_id=prayer.id)][0] == "archive"


@pytest.mark.asyncio
async def test_week_start_preference_month_boundaries_and_earlier_periods(monkeypatch, rolled_back_db_session) -> None:
    seed = await _seed(rolled_back_db_session)
    # 2198-03-04 is the Sunday after DAY_3.
    sunday = DAY_3 + timedelta(days=1)
    diaries = DiaryRepository(rolled_back_db_session)
    alice_sunday = await diaries.create(user_id=seed.alice, entry_date=sunday, title="Sunday", body="B")
    bob_sunday = await diaries.create(user_id=seed.bob, entry_date=sunday, title="Sunday", body="B")
    february = await diaries.create(user_id=seed.alice, entry_date=date(2198, 2, 28), title="February", body="B")

    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, actor):
        alice_week = await _get(client, sunday)
        assert (alice_week["from"], alice_week["to"], _ids(alice_week["diaries"])) == (str(sunday), "2198-03-10", [str(alice_sunday.id)])

        # One day before `from` selects the previous period.
        previous = await _get(client, date.fromisoformat(alice_week["from"]) - timedelta(days=1))
        assert (previous["from"], previous["to"]) == ("2198-02-25", str(DAY_3))
        assert str(february.id) in _ids(previous["diaries"])

        march = await _get(client, sunday, "month")
        assert (march["period"], march["from"], march["to"]) == ("month", "2198-03-01", "2198-03-31")
        assert str(february.id) not in _ids(march["diaries"])
        assert len(march["diaries"]) == 5
        assert _ids((await _get(client, date(2198, 2, 1), "month"))["diaries"]) == [str(february.id)]

        actor[0] = UserContext(user_id=BOB_AUTH)
        bob_week = await _get(client, sunday)
        assert (bob_week["from"], bob_week["to"]) == ("2198-02-26", str(sunday))
        assert _ids(bob_week["diaries"]) == [str(bob_sunday.id), str(seed.ids["bob_diary"])]


@pytest.mark.asyncio
async def test_review_reads_only_the_callers_records_and_reflects_source_changes(monkeypatch, rolled_back_db_session) -> None:
    await skip_unless_prayer_lifecycle(rolled_back_db_session)
    seed = await _seed(rolled_back_db_session)
    diaries = DiaryRepository(rolled_back_db_session)
    prayers = PersonalPrayerRepository(rolled_back_db_session)
    prayer = await prayers.create(user_id=seed.alice, prayer_date=DAY_2, title="Alice", body="Private")

    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, actor):
        before = await _get(client, DAY_2)
        assert [(item["kind"], item["id"], item["prayerId"]) for item in before["prayerProgress"]] == [("created", str(prayer.id), str(prayer.id))]

        await diaries.update_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day1"], title="Edited", body="New text", entry_date=DAY_3)
        await diaries.update_for_user(
            user_id=seed.alice, diary_id=seed.ids["diary_day2_late"], title="Evening", body="Moved", entry_date=DAY_2 - timedelta(days=30)
        )
        await diaries.delete_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day2_listen"])
        await prayers.delete_for_user(user_id=seed.alice, prayer_id=prayer.id)

        # Saved again through Today: the same record, with the new text.
        await DevotionRepository(rolled_back_db_session).upsert_lesson_note(seed.alice, DAY_2, "Added later", ["Edited answer"], [])

        after = await _get(client, DAY_2)
        assert [(item["id"], item["body"], item["reflects"]) for item in after["devotionResponses"]] == [
            (str(seed.ids["response_day2"]), "Added later", ["Edited answer"]),
            (str(seed.ids["response_day1"]), "Quiet heart", ["Be still"]),
        ]
        assert [(item["id"], item["title"]) for item in after["diaries"]] == [
            (str(seed.ids["diary_day1"]), "Edited"),
            (str(seed.ids["diary_day1_backdated"]), "Remembering"),
        ]
        assert after["prayerProgress"] == []

        await prayers.create(user_id=seed.alice, prayer_date=DAY_2, title="Alice again", body="Private")
        actor[0] = UserContext(user_id=BOB_AUTH)
        bob = await _get(client, DAY_2)
        assert (_ids(bob["diaries"]), _ids(bob["devotionResponses"])) == ([str(seed.ids["bob_diary"])], [str(seed.ids["bob_response"])])
        assert bob["prayerProgress"] == []


@pytest.mark.asyncio
async def test_empty_period_defaults_to_week_and_returns_empty_sections(monkeypatch, rolled_back_db_session) -> None:
    seed = await _seed(rolled_back_db_session)
    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, _):
        response = await client.get(URL, params={"date": "2197-01-01"})
        assert response.status_code == 200
        body = response.json()
        assert body["period"] == "week"
        assert (body["diaries"], body["devotionResponses"], body["prayerProgress"]) == ([], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{}, {"date": "yesterday"}, {"date": "2198-02-29"}, {"date": "2198-03-01", "period": "year"}])
async def test_invalid_requests_are_rejected(monkeypatch, rolled_back_db_session, params: dict) -> None:
    seed = await _seed(rolled_back_db_session)
    async with _client(monkeypatch, rolled_back_db_session, seed) as (client, _):
        assert (await client.get(URL, params=params)).status_code == 422
