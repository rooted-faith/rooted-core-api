"""Application-service tests for Personal prayers: original preservation, dated history, status, archive, deletion, owner isolation."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.application.journal.commands import (
    AddPrayerFollowupCommand,
    ChangePrayerStatusCommand,
    CreatePersonalPrayerCommand,
    PersonalPrayerListQuery,
    UpdatePrayerFollowupCommand,
)
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.domain.journal.constants import JournalErrorCode, PersonalPrayerFilter, PersonalPrayerStatus, PrayerEventKind
from portal.domain.journal.entities import PersonalPrayer, PersonalPrayerSummary, PrayerEvent
from portal.exceptions.responses import BadRequestException, ConflictErrorException, NotFoundException, UnauthorizedException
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

    async def lock_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        return self._owned(user_id, prayer_id)

    @staticmethod
    def _matches(prayer: PersonalPrayer, prayer_filter: PersonalPrayerFilter) -> bool:
        if prayer_filter == PersonalPrayerFilter.ARCHIVED:
            return prayer.is_archived
        return not prayer.is_archived and (prayer_filter == PersonalPrayerFilter.ALL or prayer.status.value == prayer_filter.value)

    async def list_for_user(self, *, user_id: UUID, prayer_filter: PersonalPrayerFilter, page: int, page_size: int) -> tuple[list[PersonalPrayerSummary], int]:
        summaries = []
        for prayer in self._prayers.values():
            if prayer.user_id != user_id or not self._matches(prayer, prayer_filter):
                continue
            events = self._events_of(prayer.id)
            last_activity_at = max([prayer.created_at, *(event.created_at for event in events)])
            summaries.append(
                PersonalPrayerSummary(
                    **prayer.model_dump(),
                    last_activity_at=last_activity_at,
                    followup_count=sum(event.kind == PrayerEventKind.FOLLOWUP for event in events),
                    latest_event=events[0] if events else None,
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
        return self._add_event(prayer_id, PrayerEventKind.FOLLOWUP, event_date, body=body)

    def _add_event(self, prayer_id: UUID, kind: PrayerEventKind, event_date: date, **fields) -> PrayerEvent:
        now = self._clock[0]
        event = PrayerEvent(id=uuid4(), prayer_id=prayer_id, kind=kind, date=event_date, created_at=now, updated_at=now, **fields)
        self._events[event.id] = event
        return event

    def _update_prayer(self, prayer: PersonalPrayer, **changes) -> PersonalPrayer:
        self._prayers[prayer.id] = prayer.model_copy(update={**changes, "updated_at": self._clock[0]})
        return self._prayers[prayer.id]

    async def change_status_for_user(
        self, *, user_id: UUID, prayer_id: UUID, from_status: PersonalPrayerStatus, to_status: PersonalPrayerStatus, event_date: date, body: str | None
    ) -> PersonalPrayer | None:
        prayer = self._owned(user_id, prayer_id)
        if prayer is None or prayer.is_archived or prayer.status != from_status:
            return None
        self._add_event(prayer_id, PrayerEventKind.STATUS_CHANGE, event_date, body=body, from_status=from_status, to_status=to_status)
        return self._update_prayer(prayer, status=to_status)

    async def archive_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        prayer = self._owned(user_id, prayer_id)
        if prayer is None or prayer.is_archived:
            return None
        self._add_event(prayer_id, PrayerEventKind.ARCHIVE, event_date)
        return self._update_prayer(prayer, archived_at=self._clock[0])

    async def restore_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        prayer = self._owned(user_id, prayer_id)
        if prayer is None or not prayer.is_archived:
            return None
        self._add_event(prayer_id, PrayerEventKind.RESTORE, event_date)
        return self._update_prayer(prayer, archived_at=None)

    async def delete_for_user(self, *, user_id: UUID, prayer_id: UUID) -> bool:
        if self._owned(user_id, prayer_id) is None:
            return False
        del self._prayers[prayer_id]
        self._events = {event_id: event for event_id, event in self._events.items() if event.prayer_id != prayer_id}
        return True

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


async def _change_status(service: PersonalPrayerService, prayer_id: UUID, status: str, body: str | None = None, auth_user_id: UUID = ALICE_AUTH_ID):
    command = ChangePrayerStatusCommand(status=PersonalPrayerStatus(status), body=body)
    return await service.change_status(auth_user_id=auth_user_id, prayer_id=prayer_id, command=command, time_zone=TZ)


@pytest.mark.asyncio
async def test_status_changes_are_retained_as_dated_transitions():
    service, _, clock = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))
    prayer = await _create(service)

    clock[0] = datetime(2026, 9, 11, 2, 0, tzinfo=timezone.utc)
    answered = await _change_status(service, prayer.id, "answered", "  We made peace.  ")
    assert answered.status == PersonalPrayerStatus.ANSWERED
    [first] = answered.events
    assert (first.kind, first.from_status, first.to_status) == (PrayerEventKind.STATUS_CHANGE, PersonalPrayerStatus.ONGOING, PersonalPrayerStatus.ANSWERED)
    assert (first.body, first.date) == ("We made peace.", date(2026, 9, 10))

    clock[0] += timedelta(days=1)
    reopened = await _change_status(service, prayer.id, "ongoing", "   ")
    assert reopened.status == PersonalPrayerStatus.ONGOING
    assert (reopened.title, reopened.body, reopened.date) == (prayer.title, prayer.body, prayer.date)
    assert [(event.from_status, event.to_status, event.body) for event in reopened.events] == [
        (PersonalPrayerStatus.ANSWERED, PersonalPrayerStatus.ONGOING, None),
        (PersonalPrayerStatus.ONGOING, PersonalPrayerStatus.ANSWERED, "We made peace."),
    ]


@pytest.mark.asyncio
async def test_released_prayer_may_return_to_ongoing():
    service, _, _ = _make_service()
    prayer = await _create(service)

    assert (await _change_status(service, prayer.id, "released")).status == PersonalPrayerStatus.RELEASED
    assert (await _change_status(service, prayer.id, "ongoing")).status == PersonalPrayerStatus.ONGOING


@pytest.mark.asyncio
async def test_selecting_the_current_status_adds_no_history():
    service, _, _ = _make_service()
    prayer = await _create(service)
    answered = await _change_status(service, prayer.id, "answered")

    again = await _change_status(service, prayer.id, "answered", "Said twice")

    assert again == answered


@pytest.mark.asyncio
async def test_status_change_cannot_be_edited_or_deleted_as_a_followup():
    service, _, _ = _make_service()
    prayer = await _create(service)
    [transition] = (await _change_status(service, prayer.id, "answered", "Thanks")).events

    with pytest.raises(NotFoundException) as edit:
        await service.update_followup(
            auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=transition.id, command=UpdatePrayerFollowupCommand(body="Rewritten")
        )
    assert edit.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND
    with pytest.raises(NotFoundException) as delete:
        await service.delete_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=transition.id)
    assert delete.value.error_code == JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND

    assert (await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)).events == [transition]


@pytest.mark.asyncio
async def test_archived_prayer_is_readable_but_rejects_every_content_change_until_restored():
    service, _, clock = _make_service()
    prayer = await _create(service)
    followup = await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Update"), time_zone=TZ)
    clock[0] += timedelta(hours=1)
    await _change_status(service, prayer.id, "released", "Entrusted")
    clock[0] += timedelta(hours=1)

    archived = await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)
    assert archived.status == PersonalPrayerStatus.RELEASED
    assert archived.archived_at == clock[0]
    assert [event.kind for event in archived.events] == [PrayerEventKind.ARCHIVE, PrayerEventKind.STATUS_CHANGE, PrayerEventKind.FOLLOWUP]

    refused = [
        lambda: service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="X"), time_zone=TZ),
        lambda: service.update_followup(
            auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=followup.id, command=UpdatePrayerFollowupCommand(body="X")
        ),
        lambda: service.delete_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, followup_id=followup.id),
        lambda: _change_status(service, prayer.id, "ongoing"),
        lambda: _change_status(service, prayer.id, "released"),
    ]
    for attempt in refused:
        with pytest.raises(ConflictErrorException) as excinfo:
            await attempt()
        assert excinfo.value.error_code == JournalErrorCode.PRAYER_ARCHIVED
    assert await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id) == archived

    clock[0] += timedelta(hours=1)
    restored = await service.restore_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)
    assert restored.status == PersonalPrayerStatus.RELEASED
    assert restored.archived_at is None
    assert restored.events[0].kind == PrayerEventKind.RESTORE
    assert restored.events[1:] == archived.events
    assert (await _change_status(service, prayer.id, "ongoing")).status == PersonalPrayerStatus.ONGOING


@pytest.mark.asyncio
async def test_repeated_archive_or_restore_adds_no_history():
    service, _, clock = _make_service()
    prayer = await _create(service)

    untouched = await service.restore_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)
    assert untouched == prayer

    archived = await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)
    clock[0] += timedelta(hours=1)
    assert await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ) == archived


@pytest.mark.asyncio
async def test_list_filters_default_to_ongoing_and_keep_archived_separate():
    service, _, clock = _make_service()
    ids = {}
    for title in ("ongoing", "answered", "released", "archived"):
        ids[title] = (await _create(service, title=title)).id
        clock[0] += timedelta(hours=1)
    await _change_status(service, ids["released"], "released")
    clock[0] += timedelta(hours=1)
    await _change_status(service, ids["answered"], "answered")
    await _change_status(service, ids["archived"], "answered")
    await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=ids["archived"], time_zone=TZ)

    async def titles(**query) -> list[str]:
        page = await service.list_prayers(auth_user_id=ALICE_AUTH_ID, query=PersonalPrayerListQuery(**query))
        assert page.total == len(page.items)
        return [item.title for item in page.items]

    assert await titles() == ["ongoing"]
    assert await titles(prayer_filter=PersonalPrayerFilter.ANSWERED) == ["answered"]
    assert await titles(prayer_filter=PersonalPrayerFilter.RELEASED) == ["released"]
    assert await titles(prayer_filter=PersonalPrayerFilter.ARCHIVED) == ["archived"]
    assert await titles(prayer_filter=PersonalPrayerFilter.ALL) == ["answered", "released", "ongoing"]


@pytest.mark.asyncio
@pytest.mark.parametrize("archive_first", [False, True])
async def test_whole_deletion_removes_the_original_and_all_history(archive_first):
    service, repo, _ = _make_service()
    prayer = await _create(service)
    other = await _create(service, title="Other")
    await service.add_followup(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=AddPrayerFollowupCommand(body="Update"), time_zone=TZ)
    await _change_status(service, prayer.id, "answered")
    if archive_first:
        await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)

    await service.delete_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)

    assert set(repo._prayers) == {other.id}
    assert repo._events == {}
    with pytest.raises(NotFoundException) as gone:
        await service.delete_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id)
    assert gone.value.error_code == JournalErrorCode.PRAYER_NOT_FOUND


@pytest.mark.asyncio
async def test_lifecycle_writes_require_a_valid_time_zone():
    service, _, _ = _make_service()
    prayer = await _create(service)

    attempts = [
        lambda: service.change_status(
            auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, command=ChangePrayerStatusCommand(status=PersonalPrayerStatus.ANSWERED), time_zone=None
        ),
        lambda: service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone="Mars/Olympus"),
        lambda: service.restore_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=None),
    ]
    for attempt in attempts:
        with pytest.raises(BadRequestException) as excinfo:
            await attempt()
        assert excinfo.value.error_code == JournalErrorCode.INVALID_TIME_ZONE
    assert await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id) == prayer


@pytest.mark.asyncio
async def test_another_end_user_cannot_change_archive_restore_or_delete_a_prayer():
    service, _, _ = _make_service()
    prayer = await _create(service)
    before = await service.archive_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id, time_zone=TZ)

    attempts = [
        lambda: _change_status(service, prayer.id, "answered", auth_user_id=BOB_AUTH_ID),
        lambda: service.archive_prayer(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id, time_zone=TZ),
        lambda: service.restore_prayer(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id, time_zone=TZ),
        lambda: service.delete_prayer(auth_user_id=BOB_AUTH_ID, prayer_id=prayer.id),
    ]
    for attempt in attempts:
        with pytest.raises(NotFoundException) as excinfo:
            await attempt()
        assert excinfo.value.error_code == JournalErrorCode.PRAYER_NOT_FOUND
    assert await service.get_prayer(auth_user_id=ALICE_AUTH_ID, prayer_id=prayer.id) == before
