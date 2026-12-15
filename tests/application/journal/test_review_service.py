"""Application-service tests for Journey review: period selection, source sections, and owner scoping."""

from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from portal.application.journal.commands import JourneyReviewQuery
from portal.application.journal.review_service import JourneyReviewService
from portal.domain.app.entities import UserPreferences
from portal.domain.journal.constants import JournalSource, PrayerProgressKind, ReviewPeriod
from portal.domain.journal.entities import PrayerProgress, TimelineRecord
from portal.exceptions.responses import NotFoundException, UnauthorizedException
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, ALICE_END_USER_ID, BOB_AUTH_ID, BOB_END_USER_ID, StubEndUserRepository

CREATED = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
SUNDAY = date(2026, 12, 13)


class StubRangeReads:
    """Stands in for both the timeline and the prayer repository and records the requested ranges."""

    def __init__(self) -> None:
        self.records: list[TimelineRecord] = []
        self.progress: list[PrayerProgress] = []
        self.timeline_calls: list[dict[str, Any]] = []
        self.progress_calls: list[dict[str, Any]] = []

    async def list_for_user_in_range(self, **kwargs: Any) -> list[TimelineRecord]:
        self.timeline_calls.append(kwargs)
        return self.records

    async def list_progress_for_user(self, **kwargs: Any) -> list[PrayerProgress]:
        self.progress_calls.append(kwargs)
        return self.progress


class StubPreferencesRepository:
    def __init__(self, week_starts: dict[UUID, str]) -> None:
        self._week_starts = week_starts

    async def get_by_user_id(self, user_id: UUID) -> UserPreferences | None:
        week_start = self._week_starts.get(user_id)
        return UserPreferences(id=uuid4(), user_id=user_id, display_name="Test", week_start=week_start) if week_start else None


def make_service(week_starts: dict[UUID, str] | None = None) -> tuple[JourneyReviewService, StubRangeReads]:
    reads = StubRangeReads()
    if week_starts is None:
        week_starts = {ALICE_END_USER_ID: "sunday", BOB_END_USER_ID: "monday"}
    service = JourneyReviewService(
        timeline_repository=reads,
        prayer_repository=reads,
        end_user_repository=StubEndUserRepository(),
        preferences_repository=StubPreferencesRepository(week_starts),
    )
    return service, reads


async def _review(service: JourneyReviewService, auth_user_id: UUID, period: ReviewPeriod, anchor: date = SUNDAY, locale_id: UUID | None = None):
    return await service.get_review(
        auth_user_id=auth_user_id, query=JourneyReviewQuery(period=period, date=anchor), locale_id=locale_id, locale_code="zh-Hant-TW"
    )


@pytest.mark.asyncio
async def test_week_follows_each_callers_own_week_start_and_scopes_every_read_to_them() -> None:
    service, reads = make_service()
    locale_id = uuid4()

    alice = await _review(service, ALICE_AUTH_ID, ReviewPeriod.WEEK, locale_id=locale_id)
    bob = await _review(service, BOB_AUTH_ID, ReviewPeriod.WEEK)

    assert (alice.period, alice.from_date, alice.to_date) == (ReviewPeriod.WEEK, SUNDAY, date(2026, 12, 19))
    assert (bob.from_date, bob.to_date) == (date(2026, 12, 7), SUNDAY)
    alice_range = {"user_id": ALICE_END_USER_ID, "from_date": SUNDAY, "to_date": date(2026, 12, 19)}
    bob_range = {"user_id": BOB_END_USER_ID, "from_date": date(2026, 12, 7), "to_date": SUNDAY}
    assert reads.progress_calls == [alice_range, bob_range]
    assert reads.timeline_calls[0] == {**alice_range, "locale_id": locale_id, "locale_code": "zh-Hant-TW"}


@pytest.mark.asyncio
async def test_month_uses_calendar_boundaries() -> None:
    service, _ = make_service()

    result = await _review(service, BOB_AUTH_ID, ReviewPeriod.MONTH)

    assert (result.period, result.from_date, result.to_date) == (ReviewPeriod.MONTH, date(2026, 12, 1), date(2026, 12, 31))


@pytest.mark.asyncio
async def test_sources_are_split_into_their_own_sections_keeping_repository_order() -> None:
    service, reads = make_service()

    def record(source: JournalSource, **fields: Any) -> TimelineRecord:
        return TimelineRecord(source=source, id=uuid4(), date=SUNDAY, created_at=CREATED, updated_at=CREATED, **fields)

    later, response, earlier = (
        record(JournalSource.DIARY, title="Later", body="B"),
        record(JournalSource.DEVOTION, reflects=["I will listen"]),
        record(JournalSource.DIARY, title="Earlier", body="B"),
    )
    reads.records = [later, response, earlier]
    prayer_id = uuid4()
    reads.progress = [
        PrayerProgress(
            kind=PrayerProgressKind.CREATED,
            id=prayer_id,
            date=SUNDAY,
            prayer_id=prayer_id,
            prayer_title="Peace",
            body="Original",
            created_at=CREATED,
            updated_at=CREATED,
        )
    ]

    result = await _review(service, ALICE_AUTH_ID, ReviewPeriod.WEEK)

    assert [item.id for item in result.diaries] == [later.id, earlier.id]
    assert [(item.id, item.reflects) for item in result.devotion_responses] == [(response.id, ["I will listen"])]
    assert [(item.id, item.prayer_title, item.body) for item in result.prayer_progress] == [(prayer_id, "Peace", "Original")]


@pytest.mark.asyncio
async def test_period_without_records_has_three_empty_sections() -> None:
    service, _ = make_service()

    result = await _review(service, ALICE_AUTH_ID, ReviewPeriod.WEEK)

    assert (result.diaries, result.devotion_responses, result.prayer_progress) == ([], [], [])


@pytest.mark.asyncio
async def test_missing_end_user_is_unauthorized_and_missing_preferences_are_not_guessed() -> None:
    service, reads = make_service(week_starts={})

    with pytest.raises(UnauthorizedException):
        await _review(service, uuid4(), ReviewPeriod.WEEK)
    with pytest.raises(NotFoundException):
        await _review(service, ALICE_AUTH_ID, ReviewPeriod.WEEK)
    assert (reads.timeline_calls, reads.progress_calls) == ([], [])
