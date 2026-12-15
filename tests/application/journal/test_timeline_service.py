"""Application-service tests for the mixed Journal timeline: owner scoping, filter normalization, paging, and calendar ranges."""

from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from portal.application.journal.commands import TimelineDatesQuery, TimelineQuery
from portal.application.journal.timeline_service import JournalTimelineService
from portal.domain.journal.constants import JournalErrorCode, JournalSource
from portal.domain.journal.entities import TimelinePassage, TimelineRecord
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, ALICE_END_USER_ID, BOB_END_USER_ID, StubEndUserRepository

CREATED = datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)


def make_record(user_id: UUID, source: JournalSource, record_date: date, **fields: Any) -> tuple[UUID, TimelineRecord]:
    record = TimelineRecord(source=source, id=uuid4(), date=record_date, created_at=CREATED, updated_at=CREATED, **fields)
    return user_id, record


class StubTimelineRepository:
    def __init__(self, records: list[tuple[UUID, TimelineRecord]] | None = None) -> None:
        self.records = records or []
        self.calls: list[dict[str, Any]] = []

    def _owned(self, user_id: UUID) -> list[TimelineRecord]:
        return [record for owner, record in self.records if owner == user_id]

    async def list_for_user(self, **kwargs: Any) -> tuple[list[TimelineRecord], int]:
        self.calls.append(kwargs)
        owned = self._owned(kwargs["user_id"])
        start = kwargs["page"] * kwargs["page_size"]
        return owned[start : start + kwargs["page_size"]], len(owned)

    async def get_for_user(self, *, user_id: UUID, source: JournalSource, record_id: UUID, locale_id: UUID | None, locale_code: str | None):
        self.calls.append({"user_id": user_id, "locale_id": locale_id, "locale_code": locale_code})
        return next((record for record in self._owned(user_id) if record.id == record_id and record.source == source), None)

    async def list_record_dates(self, *, user_id: UUID, from_date: date, to_date: date, source: JournalSource | None) -> list[date]:
        self.calls.append({"user_id": user_id, "from_date": from_date, "to_date": to_date, "source": source})
        return sorted({record.date for record in self._owned(user_id) if from_date <= record.date <= to_date and source in (None, record.source)})


def make_service(records: list[tuple[UUID, TimelineRecord]] | None = None) -> tuple[JournalTimelineService, StubTimelineRepository]:
    repository = StubTimelineRepository(records)
    return JournalTimelineService(timeline_repository=repository, end_user_repository=StubEndUserRepository()), repository


@pytest.mark.asyncio
async def test_list_timeline_scopes_to_caller_and_forwards_filters_and_locale() -> None:
    service, repository = make_service([make_record(ALICE_END_USER_ID, JournalSource.DIARY, date(2026, 9, 8), title="A", body="B")])
    locale_id = uuid4()

    result = await service.list_timeline(
        auth_user_id=ALICE_AUTH_ID,
        query=TimelineQuery(source=JournalSource.DIARY, date=date(2026, 9, 8), text="  listen  "),
        locale_id=locale_id,
        locale_code="zh-Hant-TW",
    )

    assert result.total == 1
    call = repository.calls[0]
    assert call["user_id"] == ALICE_END_USER_ID
    assert (call["source"], call["record_date"], call["text"]) == (JournalSource.DIARY, date(2026, 9, 8), "listen")
    assert (call["locale_id"], call["locale_code"]) == (locale_id, "zh-Hant-TW")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [None, "", "   "])
async def test_blank_text_search_means_no_text_filter(text: str | None) -> None:
    service, repository = make_service()

    await service.list_timeline(auth_user_id=ALICE_AUTH_ID, query=TimelineQuery(text=text), locale_id=None, locale_code=None)

    assert repository.calls[0]["text"] is None


@pytest.mark.asyncio
async def test_list_timeline_reports_page_metadata() -> None:
    records = [make_record(ALICE_END_USER_ID, JournalSource.DIARY, date(2026, 9, day), title="T", body="B") for day in range(1, 6)]
    service, _ = make_service(records)

    result = await service.list_timeline(auth_user_id=ALICE_AUTH_ID, query=TimelineQuery(page=2, page_size=2), locale_id=None, locale_code=None)

    assert (result.page, result.page_size, result.total, result.total_pages, len(result.items)) == (2, 2, 5, 3, 1)


@pytest.mark.asyncio
async def test_empty_timeline_has_zero_pages() -> None:
    service, _ = make_service()

    result = await service.list_timeline(auth_user_id=ALICE_AUTH_ID, query=TimelineQuery(), locale_id=None, locale_code=None)

    assert (result.items, result.total, result.total_pages) == ([], 0, 0)


@pytest.mark.asyncio
async def test_get_timeline_record_returns_response_with_passage_context() -> None:
    owner, record = make_record(
        ALICE_END_USER_ID,
        JournalSource.DEVOTION,
        date(2026, 9, 9),
        reflects=["I will listen"],
        reflect_prompts=["What is God saying?"],
        passage=TimelinePassage(start="JHN.3.16", end="JHN.3.18", ref="約翰福音 3:16–3:18"),
    )
    service, _ = make_service([(owner, record)])

    result = await service.get_timeline_record(auth_user_id=ALICE_AUTH_ID, source=JournalSource.DEVOTION, record_id=record.id, locale_id=None, locale_code=None)

    assert result.id == record.id
    assert result.source == JournalSource.DEVOTION
    assert result.passage is not None and result.passage.ref == "約翰福音 3:16–3:18"
    assert result.reflects == ["I will listen"]


@pytest.mark.asyncio
async def test_get_timeline_record_hides_other_users_and_wrong_source_as_not_found() -> None:
    _, bob_record = bob = make_record(BOB_END_USER_ID, JournalSource.DIARY, date(2026, 9, 9), title="Bob", body="Private")
    _, alice_record = alice = make_record(ALICE_END_USER_ID, JournalSource.DIARY, date(2026, 9, 9), title="Alice", body="Mine")
    service, _ = make_service([bob, alice])

    for source, record_id in [(JournalSource.DIARY, bob_record.id), (JournalSource.DEVOTION, alice_record.id)]:
        with pytest.raises(NotFoundException) as exc_info:
            await service.get_timeline_record(auth_user_id=ALICE_AUTH_ID, source=source, record_id=record_id, locale_id=None, locale_code=None)
        assert exc_info.value.error_code == JournalErrorCode.TIMELINE_RECORD_NOT_FOUND


@pytest.mark.asyncio
async def test_list_record_dates_returns_marked_dates_for_the_range() -> None:
    records = [
        make_record(ALICE_END_USER_ID, JournalSource.DIARY, date(2026, 9, 1), title="T", body="B"),
        make_record(ALICE_END_USER_ID, JournalSource.DEVOTION, date(2026, 9, 3), reflects=["A"]),
        make_record(BOB_END_USER_ID, JournalSource.DIARY, date(2026, 9, 2), title="T", body="B"),
    ]
    service, _ = make_service(records)

    result = await service.list_record_dates(auth_user_id=ALICE_AUTH_ID, query=TimelineDatesQuery(from_date=date(2026, 9, 1), to_date=date(2026, 9, 30)))

    assert (result.from_date, result.to_date, result.dates) == (date(2026, 9, 1), date(2026, 9, 30), [date(2026, 9, 1), date(2026, 9, 3)])


@pytest.mark.asyncio
@pytest.mark.parametrize(("from_date", "to_date"), [(date(2026, 9, 2), date(2026, 9, 1)), (date(2026, 1, 1), date(2027, 1, 2))])
async def test_list_record_dates_rejects_reversed_or_oversized_ranges(from_date: date, to_date: date) -> None:
    service, repository = make_service()

    with pytest.raises(BadRequestException) as exc_info:
        await service.list_record_dates(auth_user_id=ALICE_AUTH_ID, query=TimelineDatesQuery(from_date=from_date, to_date=to_date))

    assert exc_info.value.error_code == JournalErrorCode.TIMELINE_DATE_RANGE_INVALID
    assert repository.calls == []


@pytest.mark.asyncio
async def test_list_record_dates_accepts_a_full_leap_year_range() -> None:
    service, _ = make_service()

    result = await service.list_record_dates(auth_user_id=ALICE_AUTH_ID, query=TimelineDatesQuery(from_date=date(2028, 1, 1), to_date=date(2028, 12, 31)))

    assert result.dates == []


@pytest.mark.asyncio
async def test_credentials_without_end_user_are_unauthorized() -> None:
    service, _ = make_service()

    with pytest.raises(UnauthorizedException):
        await service.list_timeline(auth_user_id=uuid4(), query=TimelineQuery(), locale_id=None, locale_code=None)
