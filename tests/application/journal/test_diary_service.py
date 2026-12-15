"""Application-service tests for private Diary CRUD, local-date rules, and owner isolation."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.application.journal.commands import CreateDiaryCommand, DiaryListQuery, UpdateDiaryCommand
from portal.application.journal.diary_service import DiaryService
from portal.domain.app.entities import EndUser
from portal.domain.journal.constants import JournalErrorCode
from portal.domain.journal.entities import DiaryEntry
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException

ALICE_AUTH_ID = UUID("11111111-1111-1111-1111-111111111111")
ALICE_END_USER_ID = UUID("22222222-2222-2222-2222-222222222222")
BOB_AUTH_ID = UUID("33333333-3333-3333-3333-333333333333")
BOB_END_USER_ID = UUID("44444444-4444-4444-4444-444444444444")


class StubEndUserRepository:
    def __init__(self, mapping: dict[UUID, UUID] | None = None) -> None:
        self._mapping = mapping if mapping is not None else {ALICE_AUTH_ID: ALICE_END_USER_ID, BOB_AUTH_ID: BOB_END_USER_ID}

    async def get_by_auth_user_id(self, auth_user_id: UUID) -> EndUser | None:
        end_user_id = self._mapping.get(auth_user_id)
        if end_user_id is None:
            return None
        return EndUser(id=end_user_id, auth_user_id=auth_user_id)

    async def get_by_id(self, end_user_id: UUID) -> EndUser | None:
        for auth_id, eu_id in self._mapping.items():
            if eu_id == end_user_id:
                return EndUser(id=eu_id, auth_user_id=auth_id)
        return None

    async def create(self, auth_user_id: UUID) -> EndUser:
        end_user_id = uuid4()
        self._mapping[auth_user_id] = end_user_id
        return EndUser(id=end_user_id, auth_user_id=auth_user_id)


class StubDiaryRepository:
    def __init__(self, clock: list[datetime]) -> None:
        self._clock = clock
        self._entries: dict[UUID, DiaryEntry] = {}

    async def create(self, *, user_id: UUID, entry_date: date, title: str, body: str) -> DiaryEntry:
        now = self._clock[0]
        entry = DiaryEntry(id=uuid4(), user_id=user_id, date=entry_date, title=title, body=body, created_at=now, updated_at=now)
        self._entries[entry.id] = entry
        return entry

    async def get_for_user(self, *, user_id: UUID, diary_id: UUID) -> DiaryEntry | None:
        entry = self._entries.get(diary_id)
        if entry is None or entry.user_id != user_id:
            return None
        return entry

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[DiaryEntry], int]:
        owned = [entry for entry in self._entries.values() if entry.user_id == user_id]
        owned.sort(key=lambda item: (item.date, item.created_at, item.id), reverse=True)
        start = page * page_size
        return owned[start : start + page_size], len(owned)

    async def update_for_user(self, *, user_id: UUID, diary_id: UUID, title: str, body: str, entry_date: date) -> DiaryEntry | None:
        existing = self._entries.get(diary_id)
        if existing is None or existing.user_id != user_id:
            return None
        updated = existing.model_copy(update={"title": title, "body": body, "date": entry_date, "updated_at": self._clock[0]})
        self._entries[diary_id] = updated
        return updated

    async def delete_for_user(self, *, user_id: UUID, diary_id: UUID) -> bool:
        existing = self._entries.get(diary_id)
        if existing is None or existing.user_id != user_id:
            return False
        del self._entries[diary_id]
        return True


def _make_service(now_utc: datetime | None = None, user_mapping: dict[UUID, UUID] | None = None):
    clock = [now_utc or datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc)]
    repo = StubDiaryRepository(clock)
    service = DiaryService(diary_repository=repo, end_user_repository=StubEndUserRepository(user_mapping), now_provider=lambda: clock[0])
    return service, repo, clock


@pytest.mark.asyncio
async def test_create_diary_defaults_date_to_caller_local_today_and_trims_fields():
    # 2026-09-09T02:00Z is 2026-09-08 in America/Toronto and 2026-09-09 in Asia/Taipei.
    service, _, _ = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))

    created = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="  Quiet morning  ", body="  Grateful for peace today.  "), time_zone="America/Toronto"
    )

    assert created.date == date(2026, 9, 8)
    assert created.title == "Quiet morning"
    assert created.body == "Grateful for peace today."
    assert created.created_at == created.updated_at


@pytest.mark.asyncio
async def test_create_diary_accepts_past_date_and_rejects_future_local_date():
    service, _, _ = _make_service(datetime(2026, 9, 9, 2, 0, tzinfo=timezone.utc))

    past = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID,
        command=CreateDiaryCommand(title="Yesterday", body="Walked by the river.", date=date(2026, 9, 7)),
        time_zone="America/Toronto",
    )
    assert past.date == date(2026, 9, 7)

    with pytest.raises(BadRequestException) as exc_info:
        await service.create_diary(
            auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Tomorrow", body="Not yet.", date=date(2026, 9, 9)), time_zone="America/Toronto"
        )
    assert exc_info.value.error_code == JournalErrorCode.DIARY_DATE_IN_FUTURE


@pytest.mark.asyncio
@pytest.mark.parametrize("time_zone", [None, "", "Not/A_Zone"])
async def test_create_diary_rejects_missing_or_invalid_timezone(time_zone):
    service, _, _ = _make_service()

    with pytest.raises(BadRequestException) as exc_info:
        await service.create_diary(auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Title", body="Body"), time_zone=time_zone)
    assert exc_info.value.error_code == JournalErrorCode.INVALID_TIME_ZONE


@pytest.mark.asyncio
async def test_create_diary_requires_non_whitespace_title_and_body_without_deriving_title():
    service, _, _ = _make_service()

    with pytest.raises(BadRequestException) as title_exc:
        await service.create_diary(
            auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="   \n\t ", body="First line should never become the title"), time_zone="Asia/Taipei"
        )
    assert title_exc.value.error_code == JournalErrorCode.DIARY_TITLE_REQUIRED

    with pytest.raises(BadRequestException) as body_exc:
        await service.create_diary(auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Valid title", body="   "), time_zone="Asia/Taipei")
    assert body_exc.value.error_code == JournalErrorCode.DIARY_BODY_REQUIRED


@pytest.mark.asyncio
async def test_edit_diary_keeps_identity_created_at_and_record_date_separate_from_updated_at():
    service, _, clock = _make_service(datetime(2026, 9, 9, 10, 0, tzinfo=timezone.utc))
    created = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Yesterday note", body="Initial body", date=date(2026, 9, 8)), time_zone="UTC"
    )

    clock[0] = datetime(2026, 9, 10, 15, 30, tzinfo=timezone.utc)
    updated = await service.update_diary(
        auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(body="  Corrected body  ", fields_set=frozenset({"body"})), time_zone=None
    )

    assert updated.id == created.id
    assert updated.date == date(2026, 9, 8)
    assert updated.title == "Yesterday note"
    assert updated.body == "Corrected body"
    assert updated.created_at == created.created_at
    assert updated.updated_at == datetime(2026, 9, 10, 15, 30, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_edit_diary_validates_date_title_body_and_non_empty_patch():
    service, _, _ = _make_service(datetime(2026, 9, 9, 10, 0, tzinfo=timezone.utc))
    created = await service.create_diary(auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Title", body="Body"), time_zone="UTC")

    with pytest.raises(BadRequestException) as empty_exc:
        await service.update_diary(auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(), time_zone=None)
    assert empty_exc.value.error_code == JournalErrorCode.DIARY_UPDATE_EMPTY

    with pytest.raises(BadRequestException) as blank_title_exc:
        await service.update_diary(
            auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(title="  ", fields_set=frozenset({"title"})), time_zone=None
        )
    assert blank_title_exc.value.error_code == JournalErrorCode.DIARY_TITLE_REQUIRED

    with pytest.raises(BadRequestException) as tz_exc:
        await service.update_diary(
            auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(date=date(2026, 9, 8), fields_set=frozenset({"date"})), time_zone=None
        )
    assert tz_exc.value.error_code == JournalErrorCode.INVALID_TIME_ZONE

    with pytest.raises(BadRequestException) as future_exc:
        await service.update_diary(
            auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(date=date(2026, 9, 10), fields_set=frozenset({"date"})), time_zone="UTC"
        )
    assert future_exc.value.error_code == JournalErrorCode.DIARY_DATE_IN_FUTURE

    redated = await service.update_diary(
        auth_user_id=ALICE_AUTH_ID, diary_id=created.id, command=UpdateDiaryCommand(date=date(2026, 9, 5), fields_set=frozenset({"date"})), time_zone="UTC"
    )
    assert redated.date == date(2026, 9, 5)


@pytest.mark.asyncio
async def test_list_orders_by_date_desc_then_created_at_desc_and_paginates():
    service, _, clock = _make_service(datetime(2026, 9, 9, 8, 0, tzinfo=timezone.utc))
    first = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Sept 8 early", body="A", date=date(2026, 9, 8)), time_zone="UTC"
    )
    clock[0] += timedelta(hours=1)
    second = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Sept 9", body="B", date=date(2026, 9, 9)), time_zone="UTC"
    )
    clock[0] += timedelta(hours=1)
    third = await service.create_diary(
        auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Sept 8 later", body="C", date=date(2026, 9, 8)), time_zone="UTC"
    )

    page0 = await service.list_diaries(auth_user_id=ALICE_AUTH_ID, query=DiaryListQuery(page=0, page_size=2))
    page1 = await service.list_diaries(auth_user_id=ALICE_AUTH_ID, query=DiaryListQuery(page=1, page_size=2))

    assert [item.id for item in page0.items] == [second.id, third.id]
    assert page0.total == 3
    assert page0.total_pages == 2
    assert [item.id for item in page1.items] == [first.id]


@pytest.mark.asyncio
async def test_owner_isolation_and_delete_behavior():
    service, _, _ = _make_service()
    alice_diary = await service.create_diary(auth_user_id=ALICE_AUTH_ID, command=CreateDiaryCommand(title="Alice", body="Secret"), time_zone="UTC")

    bob_list = await service.list_diaries(auth_user_id=BOB_AUTH_ID, query=DiaryListQuery())
    assert bob_list.items == []
    assert bob_list.total == 0
    assert bob_list.total_pages == 0

    with pytest.raises(NotFoundException) as read_exc:
        await service.get_diary(auth_user_id=BOB_AUTH_ID, diary_id=alice_diary.id)
    assert read_exc.value.error_code == JournalErrorCode.DIARY_NOT_FOUND

    with pytest.raises(NotFoundException) as update_exc:
        await service.update_diary(
            auth_user_id=BOB_AUTH_ID, diary_id=alice_diary.id, command=UpdateDiaryCommand(title="Hijacked", fields_set=frozenset({"title"})), time_zone=None
        )
    assert update_exc.value.error_code == JournalErrorCode.DIARY_NOT_FOUND

    with pytest.raises(NotFoundException) as delete_exc:
        await service.delete_diary(auth_user_id=BOB_AUTH_ID, diary_id=alice_diary.id)
    assert delete_exc.value.error_code == JournalErrorCode.DIARY_NOT_FOUND

    await service.delete_diary(auth_user_id=ALICE_AUTH_ID, diary_id=alice_diary.id)
    with pytest.raises(NotFoundException):
        await service.get_diary(auth_user_id=ALICE_AUTH_ID, diary_id=alice_diary.id)


@pytest.mark.asyncio
async def test_credential_without_end_user_is_rejected():
    service, _, _ = _make_service(user_mapping={})
    with pytest.raises(UnauthorizedException):
        await service.list_diaries(auth_user_id=ALICE_AUTH_ID, query=DiaryListQuery())
