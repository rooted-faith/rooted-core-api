"""Application-service tests for Personal prayers and dated followups: original preservation, local dates, owner isolation."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.application.journal.commands import AddPrayerFollowupCommand, CreatePersonalPrayerCommand, PersonalPrayerListQuery, UpdatePrayerFollowupCommand
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.domain.journal.constants import JournalErrorCode, PersonalPrayerStatus, PrayerEventKind
from portal.domain.journal.entities import PersonalPrayer, PersonalPrayerSummary, PrayerEvent
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, BOB_AUTH_ID, StubEndUserRepository

TZ = "America/Toronto"


class StubPersonalPrayerRepository:
    def __init__(self, clock: list[datetime]) -> None:
        self._clock = clock
        self._prayers: dict[UUID, PersonalPrayer] = {}
        self._events: dict[UUID, PrayerEvent] = {}

    def _owned(self, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        prayer = self._prayers.get(prayer_id)
        return prayer if prayer is not None and prayer.user_id == user_id else None

    def _events_of(self, prayer_id: UUID) -> list[PrayerEvent]:
        events = [event for event in self._events.values() if event.prayer_id == prayer_id]
        return sorted(events, key=lambda event: (event.created_at, event.id), reverse=True)

    async def create(self, *, user_id: UUID, prayer_date: date, title: str, body: str) -> PersonalPrayer:
        now = self._clock[0]
        prayer = PersonalPrayer(
            id=uuid4(), user_id=user_id, date=prayer_date, title=title, body=body, status=PersonalPrayerStatus.ONGOING, created_at=now, updated_at=now
        )
        self._prayers[prayer.id] = prayer
        return prayer

    async def get_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        return self._owned(user_id, prayer_id)

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[PersonalPrayerSummary], int]:
        summaries = []
        for prayer in self._prayers.values():
            if prayer.user_id != user_id:
                continue
            events = self._events_of(prayer.id)
            last_activity_at = max([prayer.created_at, *(event.created_at for event in events)])
            summaries.append(
                PersonalPrayerSummary(
                    **prayer.model_dump(), last_activity_at=last_activity_at, followup_count=len(events), latest_event=events[0] if events else None
                )
            )
        summaries.sort(key=lambda item: (item.last_activity_at, item.created_at, item.id), reverse=True)
        start = page * page_size
        return summaries[start : start + page_size], len(summaries)

    async def list_events_for_user(self, *, user_id: UUID, prayer_id: UUID) -> list[PrayerEvent]:
        return self._events_of(prayer_id) if self._owned(user_id, prayer_id) else []

    async def add_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date, body: str) -> PrayerEvent | None:
        if self._owned(user_id, prayer_id) is None:
            return None
        now = self._clock[0]
        event = PrayerEvent(id=uuid4(), prayer_id=prayer_id, kind=PrayerEventKind.FOLLOWUP, date=event_date, body=body, created_at=now, updated_at=now)
        self._events[event.id] = event
        return event

    def _owned_followup(self, user_id: UUID, prayer_id: UUID, followup_id: UUID) -> PrayerEvent | None:
        event = self._events.get(followup_id)
        if event is None or event.prayer_id != prayer_id or event.kind != PrayerEventKind.FOLLOWUP or self._owned(user_id, prayer_id) is None:
            return None
        return event

    async def update_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID, body: str) -> PrayerEvent | None:
        event = self._owned_followup(user_id, prayer_id, followup_id)
        if event is None:
            return None
        updated = event.model_copy(update={"body": body, "updated_at": self._clock[0]})
        self._events[followup_id] = updated
        return updated

    async def delete_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID) -> bool:
        if self._owned_followup(user_id, prayer_id, followup_id) is None:
            return False
        del self._events[followup_id]
        return True


def _make_service(now_utc: datetime | None = None, user_mapping: dict[UUID, UUID] | None = None):
    clock = [now_utc or datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)]
    repo = StubPersonalPrayerRepository(clock)
    service = PersonalPrayerService(prayer_repository=repo, end_user_repository=StubEndUserRepository(user_mapping), now_provider=lambda: clock[0])
    return service, repo, clock


async def _create(
    service: PersonalPrayerService, title: str = "Family peace", body: str = "Lord, bring peace to our home.", auth_user_id: UUID = ALICE_AUTH_ID
):
    return await service.create_prayer(auth_user_id=auth_user_id, command=CreatePersonalPrayerCommand(title=title, body=body), time_zone=TZ)


@pytest.mark.asyncio
async def test_create_prayer_trims_original_starts_ongoing_and_dates_it_by_caller_local_day():
    service, _, _ = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))

    result = await _create(service, title="  Family peace  ", body="  Lord, bring peace.  ")

    assert result.title == "Family peace"
    assert result.body == "Lord, bring peace."
    assert result.status == PersonalPrayerStatus.ONGOING
    assert result.date == date(2026, 9, 8)
    assert result.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("time_zone", [None, "", "Mars/Olympus"])
async def test_create_prayer_requires_a_valid_time_zone(time_zone):
    service, _, _ = _make_service()

    with pytest.raises(BadRequestException) as excinfo:
        await service.create_prayer(auth_user_id=ALICE_AUTH_ID, command=CreatePersonalPrayerCommand(title="A", body="B"), time_zone=time_zone)

    assert excinfo.value.error_code == JournalErrorCode.INVALID_TIME_ZONE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "body", "error_code"), [("   ", "Body", JournalErrorCode.PRAYER_TITLE_REQUIRED), ("Title", " \n ", JournalErrorCode.PRAYER_BODY_REQUIRED)]
)
async def test_create_prayer_requires_original_title_and_body(title, body, error_code):
    service, repo, _ = _make_service()

    with pytest.raises(BadRequestException) as excinfo:
        await _create(service, title=title, body=body)

    assert excinfo.value.error_code == error_code
    assert repo._prayers == {}


@pytest.mark.asyncio
async def test_credential_without_end_user_is_unauthorized():
    service, _, _ = _make_service(user_mapping={})

    with pytest.raises(UnauthorizedException):
        await _create(service)


@pytest.mark.asyncio
async def test_followups_add_dated_history_without_rewriting_the_original():
    service, _, clock = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))
    prayer = await _create(service)

    clock[0] = datetime(2026, 9, 11, 15, 0, tzinfo=timezone.utc)
    first = await service.add_followup(
        auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="  Talked calmly.  "), time_zone=TZ
    )
    clock[0] = datetime(2026, 9, 12, 15, 0, tzinfo=timezone.utc)
    second = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Still hoping."), time_zone=TZ)

    assert first.kind == PrayerEventKind.FOLLOWUP
    assert first.body == "Talked calmly."
    assert first.date == date(2026, 9, 11)
    assert second.date == date(2026, 9, 12)

    detail = await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)
    assert detail.id == prayer.id
    assert detail.title == prayer.title
    assert detail.body == prayer.body
    assert detail.date == date(2026, 9, 8)
    assert detail.created_at == prayer.created_at
    assert [event.id for event in detail.events] == [second.id, first.id]


@pytest.mark.asyncio
async def test_add_followup_rejects_blank_text_missing_time_zone_and_unknown_prayer():
    service, _, _ = _make_service()
    prayer = await _create(service)

    with pytest.raises(BadRequestException) as blank:
        await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="   "), time_zone=TZ)
    assert blank.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_BODY_REQUIRED

    with pytest.raises(BadRequestException) as no_zone:
        await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Update"), time_zone=None)
    assert no_zone.value.error_code == JournalErrorCode.INVALID_TIME_ZONE

    with pytest.raises(NotFoundException) as missing:
        await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=uuid4(), command=AddPrayerFollowupCommand(body="Update"), time_zone=TZ)
    assert missing.value.error_code == JournalErrorCode.PRAYER_NOT_FOUND


@pytest.mark.asyncio
async def test_edit_and_delete_touch_only_the_selected_followup():
    service, _, clock = _make_service()
    prayer = await _create(service)
    keep = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Keep me"), time_zone=TZ)
    clock[0] += timedelta(days=1)
    target = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Typo"), time_zone=TZ)

    clock[0] += timedelta(days=1)
    edited = await service.update_followup(
        auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=target.id, command=UpdatePrayerFollowupCommand(body="  Fixed  ")
    )
    assert edited.id == target.id
    assert edited.body == "Fixed"
    assert edited.date == target.date
    assert edited.created_at == target.created_at
    assert edited.updated_at > target.updated_at

    with pytest.raises(BadRequestException) as blank:
        await service.update_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=target.id, command=UpdatePrayerFollowupCommand(body=" "))
    assert blank.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_BODY_REQUIRED

    await service.delete_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=target.id)

    detail = await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)
    assert detail.body == prayer.body
    assert [(event.id, event.body) for event in detail.events] == [(keep.id, "Keep me")]

    with pytest.raises(NotFoundException) as gone:
        await service.delete_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=target.id)
    assert gone.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND


@pytest.mark.asyncio
async def test_followup_is_addressed_through_its_own_prayer():
    service, _, _ = _make_service()
    first = await _create(service, title="First")
    second = await _create(service, title="Second")
    followup = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=first.id, command=AddPrayerFollowupCommand(body="Update"), time_zone=TZ)

    with pytest.raises(NotFoundException) as wrong_parent:
        await service.update_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=second.id, followup_id=followup.id, command=UpdatePrayerFollowupCommand(body="X"))
    assert wrong_parent.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND


@pytest.mark.asyncio
async def test_another_end_user_cannot_read_list_or_change_a_prayer():
    service, _, _ = _make_service()
    prayer = await _create(service)
    followup = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Mine"), time_zone=TZ)

    with pytest.raises(NotFoundException) as read:
        await service.get_prayer(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id)
    assert read.value.error_code == JournalErrorCode.PRAYER_NOT_FOUND

    bob_page = await service.list_prayers(auth_user_id=BOB_AUTH_ID, query=PersonalPrayerListQuery())
    assert bob_page.total == 0
    assert bob_page.items == []

    with pytest.raises(NotFoundException) as add:
        await service.add_followup(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Intrude"), time_zone=TZ)
    assert add.value.error_code == JournalErrorCode.PRAYER_NOT_FOUND

    with pytest.raises(NotFoundException) as edit:
        await service.update_followup(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id, followup_id=followup.id, command=UpdatePrayerFollowupCommand(body="X"))
    assert edit.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND

    with pytest.raises(NotFoundException) as delete:
        await service.delete_followup(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id, followup_id=followup.id)
    assert delete.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND

    detail = await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)
    assert [(event.id, event.body) for event in detail.events] == [(followup.id, "Mine")]


@pytest.mark.asyncio
async def test_list_orders_by_latest_activity_and_summarises_history():
    service, _, clock = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))
    older = await _create(service, title="Older")
    clock[0] += timedelta(hours=1)
    newer = await _create(service, title="Newer")
    clock[0] += timedelta(hours=1)
    followup = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=older.id, command=AddPrayerFollowupCommand(body="News"), time_zone=TZ)

    page = await service.list_prayers(auth_user_id=ALICE_AUTH_ID, query=PersonalPrayerListQuery(page=0, page_size=1))

    assert page.total == 2
    assert page.total_pages == 2
    [first] = page.items
    assert first.id == older.id
    assert first.followup_count == 1
    assert first.last_activity_at == followup.created_at
    assert first.latest_event is not None
    assert first.latest_event.id == followup.id

    second_page = await service.list_prayers(auth_user_id=ALICE_AUTH_ID, query=PersonalPrayerListQuery(page=1, page_size=1))
    [second] = second_page.items
    assert second.id == newer.id
    assert second.followup_count == 0
    assert second.latest_event is None
    assert second.last_activity_at == newer.created_at


@pytest.mark.asyncio
async def test_history_follows_write_order_when_the_writer_changes_time_zone():
    service, _, clock = _make_service(datetime(2026, 9, 10, 3, 0, tzinfo=timezone.utc))
    prayer = await _create(service)
    taipei = await service.add_followup(
        auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Written in Taipei"), time_zone="Asia/Taipei"
    )
    # 03:30Z is still 2026-09-09 in Toronto, a day before Taipei's 2026-09-10.
    clock[0] += timedelta(minutes=30)
    toronto = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Then Toronto"), time_zone=TZ)
    assert toronto.date < taipei.date

    detail = await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)
    [summary] = (await service.list_prayers(auth_user_id=ALICE_AUTH_ID, query=PersonalPrayerListQuery())).items

    assert [event.id for event in detail.events] == [toronto.id, taipei.id]
    assert summary.latest_event is not None and summary.latest_event.id == toronto.id
    assert summary.last_activity_at == toronto.created_at
