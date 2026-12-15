"""Personal prayer lifecycle races and failures on real PostgreSQL (ROO-246).

Each simulated request runs the real service on its own Session, then commits or rolls back as CoreRequestMiddleware
does: handled API errors commit, unexpected exceptions roll back.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
import pytest_asyncio

from portal.application.journal.commands import AddPrayerFollowupCommand, ChangePrayerStatusCommand, CreatePersonalPrayerCommand
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.domain.app.entities import EndUser
from portal.domain.journal.constants import JournalErrorCode, PersonalPrayerStatus, PrayerEventKind
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.journal.personal_prayer_repository import PersonalPrayerRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_prayer_lifecycle
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers

TZ = "Asia/Taipei"


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    await skip_unless_prayer_lifecycle(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


def _service(session: Session, committed: Committed) -> PersonalPrayerService:
    return PersonalPrayerService(prayer_repository=PersonalPrayerRepository(session), end_user_repository=EndUsers(committed.end_users))


async def as_request(committed: Committed, call: Callable[[PersonalPrayerService], Awaitable]):
    """Run one request on its own connection; return the result or the API error code."""
    session = await open_session_or_skip()
    try:
        try:
            outcome = await call(_service(session, committed))
        except ApiBaseException as error:
            outcome = error.error_code
        except Exception:
            await session.rollback()
            raise
        await session.commit()
        return outcome
    finally:
        await session.close()


async def after_holding_lock(committed: Committed, first, second):
    """Run `first`, start `second` while `first` is uncommitted, and commit `first` only once `second` waits for its lock."""
    session = await open_session_or_skip()
    try:
        holder_pid = await session.fetchval("SELECT pg_backend_pid()")
        first_outcome = await first(_service(session, committed))
        waiting = asyncio.create_task(as_request(committed, second))
        async with asyncio.timeout(5):
            while not await committed.session.fetchval("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE $1 = ANY (pg_blocking_pids(pid)))", holder_pid):
                assert not waiting.done(), f"second request did not wait: {waiting.result()}"
                await asyncio.sleep(0.02)
        await session.commit()
        return first_outcome, await waiting
    finally:
        await session.close()


async def _prayer(committed: Committed) -> tuple[EndUser, UUID]:
    owner = await committed.end_user()
    command = CreatePersonalPrayerCommand(title="Family peace", body="Original")
    prayer = await as_request(committed, lambda service: service.create_prayer(auth_user_id=owner.auth_user_id, command=command, time_zone=TZ))
    return owner, prayer.id


def add_followup(owner: EndUser, prayer_id: UUID, body: str = "Update"):
    return lambda service: service.add_followup(auth_user_id=owner.auth_user_id, prayer_id=prayer_id, command=AddPrayerFollowupCommand(body=body), time_zone=TZ)


def change_status(owner: EndUser, prayer_id: UUID, status: PersonalPrayerStatus, body: str | None = None):
    return lambda service: service.change_status(
        auth_user_id=owner.auth_user_id, prayer_id=prayer_id, command=ChangePrayerStatusCommand(status=status, body=body), time_zone=TZ
    )


def archive(owner: EndUser, prayer_id: UUID):
    return lambda service: service.archive_prayer(auth_user_id=owner.auth_user_id, prayer_id=prayer_id, time_zone=TZ)


def delete(owner: EndUser, prayer_id: UUID):
    return lambda service: service.delete_prayer(auth_user_id=owner.auth_user_id, prayer_id=prayer_id)


def read(owner: EndUser, prayer_id: UUID):
    return lambda service: service.get_prayer(auth_user_id=owner.auth_user_id, prayer_id=prayer_id)


def _answer(owner: EndUser, prayer_id: UUID):
    return change_status(owner, prayer_id, PersonalPrayerStatus.ANSWERED)


@pytest.mark.asyncio
@pytest.mark.parametrize("write", [add_followup, _answer], ids=["followup", "status"])
async def test_write_racing_a_whole_deletion_reads_as_not_found(committed, write) -> None:
    owner, prayer_id = await _prayer(committed)

    _, outcome = await after_holding_lock(committed, delete(owner, prayer_id), write(owner, prayer_id))

    assert outcome == JournalErrorCode.PRAYER_NOT_FOUND
    assert await committed.session.fetchval("SELECT count(*) FROM journal.personal_prayer_events WHERE prayer_id = $1", prayer_id) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("write", [add_followup, _answer], ids=["followup", "status"])
async def test_write_racing_an_archive_is_refused(committed, write) -> None:
    owner, prayer_id = await _prayer(committed)

    archived, outcome = await after_holding_lock(committed, archive(owner, prayer_id), write(owner, prayer_id))

    assert outcome == JournalErrorCode.PRAYER_ARCHIVED
    assert await as_request(committed, read(owner, prayer_id)) == archived


@pytest.mark.asyncio
async def test_whole_deletion_racing_a_followup_removes_that_followup_too(committed) -> None:
    owner, prayer_id = await _prayer(committed)

    await after_holding_lock(committed, add_followup(owner, prayer_id), delete(owner, prayer_id))

    assert await as_request(committed, read(owner, prayer_id)) == JournalErrorCode.PRAYER_NOT_FOUND
    assert await committed.session.fetchval("SELECT count(*) FROM journal.personal_prayer_events WHERE prayer_id = $1", prayer_id) == 0


@pytest.mark.asyncio
async def test_repeated_status_selection_racing_itself_records_one_transition(committed) -> None:
    owner, prayer_id = await _prayer(committed)

    await after_holding_lock(committed, _answer(owner, prayer_id), _answer(owner, prayer_id))

    detail = await as_request(committed, read(owner, prayer_id))
    assert detail.status == PersonalPrayerStatus.ANSWERED
    assert [event.kind for event in detail.events] == [PrayerEventKind.STATUS_CHANGE]


@pytest.mark.asyncio
async def test_racing_transitions_chain_in_history_order(committed) -> None:
    """The waiting request began its transaction first; its transition must still be the newest history item."""
    owner, prayer_id = await _prayer(committed)
    early = await open_session_or_skip()
    try:
        await early.execute("SELECT 1")
        await as_request(committed, _answer(owner, prayer_id))
        await change_status(owner, prayer_id, PersonalPrayerStatus.RELEASED)(_service(early, committed))
        await early.commit()
    finally:
        await early.close()

    detail = await as_request(committed, read(owner, prayer_id))
    assert detail.status == PersonalPrayerStatus.RELEASED
    assert [(event.from_status, event.to_status) for event in detail.events] == [
        (PersonalPrayerStatus.ANSWERED, PersonalPrayerStatus.RELEASED),
        (PersonalPrayerStatus.ONGOING, PersonalPrayerStatus.ANSWERED),
    ]


@pytest.mark.asyncio
async def test_failed_history_write_leaves_status_and_history_intact(committed, monkeypatch) -> None:
    owner, prayer_id = await _prayer(committed)
    before = await as_request(committed, read(owner, prayer_id))

    async def fail(self, **_):
        raise RuntimeError("history write failed")

    with monkeypatch.context() as patched:
        patched.setattr(PersonalPrayerRepository, "_insert_event", fail)
        for write in (_answer, archive):
            with pytest.raises(RuntimeError):
                await as_request(committed, write(owner, prayer_id))

    assert await as_request(committed, read(owner, prayer_id)) == before
