"""Member care on real PostgreSQL: request/tracking independence, retries, and races with membership changes (ROO-141).

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest
import pytest_asyncio

from portal.application.fellowship.commands import TransferGroupMemberCommand, UpdateCareTrackingCommand
from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import CARE_TRACKING_CLEARED_REASON, CareRequestStatus, CareTrackingStatus, FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.persistence.repositories.app.end_user_repository import PreferencesRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_care_repository import FellowshipCareRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member, assign, create_group
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import as_request as as_group_request


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    missing = await session.fetchval("SELECT to_regclass('fellowship.care_request') IS NULL OR to_regclass('fellowship.care_tracking') IS NULL")
    if missing:
        await session.close()
        pytest.skip("ROO-141 tables are not migrated yet (docs/migrations/roo-141-fellowship-care-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


async def as_request(committed: Committed, call):
    """Run one request on its own connection with the care, Group, and departure services; return the result or the API error code."""
    session = await open_session_or_skip()
    end_users = EndUsers(committed.end_users)
    fellowships, groups = FellowshipRepository(session), FellowshipGroupRepository(session)
    services = SimpleNamespace(
        care=FellowshipCareService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, care_repository=FellowshipCareRepository(session)
        ),
        groups=FellowshipGroupService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=StubCapacitySettings()
        ),
        departures=FellowshipDepartureService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            admission_repository=FellowshipAdmissionRepository(session),
            primary_fellowship_store=PrimaryFellowshipStore(PreferencesRepository(session)),
        ),
    )
    try:
        try:
            outcome = await call(services)
        except ApiBaseException as error:
            outcome = error.error_code
        await session.commit()
        return outcome
    finally:
        await session.close()


def submit(member: EndUser, fellowship_id: UUID):
    async def call(services):
        return (await services.care.submit_request(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)).id

    return call


def acknowledge(manager: EndUser, fellowship_id: UUID, member: EndUser):
    async def call(services):
        record = await services.care.acknowledge_request(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, user_id=member.id)
        return record.request.acknowledged_by_user_id

    return call


def track(manager: EndUser, fellowship_id: UUID, member: EndUser, status: str):
    async def call(services):
        command = UpdateCareTrackingCommand(fellowship_id=fellowship_id, user_id=member.id, status=status)
        return (await services.care.update_tracking(auth_user_id=manager.auth_user_id, command=command)).tracking.status.value

    return call


def clear_tracking(manager: EndUser, fellowship_id: UUID, member: EndUser):
    async def call(services):
        record = await services.care.clear_tracking(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, user_id=member.id)
        return None if record.tracking is None else record.tracking.status.value

    return call


async def care_rows(committed: Committed, member: EndUser) -> tuple[int, int, int]:
    """(open requests, all requests, active tracking rows) stored for the member in this Fellowship, ended memberships included."""
    row_filter = "membership_id IN (SELECT id FROM fellowship.membership WHERE fellowship_id = $1 AND user_id = $2)"
    counts = []
    for query in (
        f"SELECT count(*) FROM fellowship.care_request WHERE status = 'open' AND {row_filter}",
        f"SELECT count(*) FROM fellowship.care_request WHERE {row_filter}",
        f"SELECT count(*) FROM fellowship.care_tracking WHERE is_deleted = false AND {row_filter}",
    ):
        counts.append(await committed.session.fetchval(query, committed.fellowship_id, member.id))
    return tuple(counts)


@pytest.mark.asyncio
async def test_real_repository_keeps_request_and_tracking_independent(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member = await add_member(committed)
    fellowship_id = committed.fellowship_id

    request_id = await as_request(committed, submit(member, fellowship_id))
    assert await as_request(committed, submit(member, fellowship_id)) == request_id
    assert await as_request(committed, acknowledge(owner, fellowship_id, member)) == owner.id
    assert await as_request(committed, track(owner, fellowship_id, member, "pending")) == "pending"
    assert await as_request(committed, track(owner, fellowship_id, member, "completed")) == "completed"

    async def read(services):
        mine = await services.care.get_my_request(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)
        listed = await services.care.list_records(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id)
        return mine, listed

    mine, listed = await as_request(committed, read)
    assert (mine.request.id, mine.request.status, mine.request.acknowledged_by_user_id) == (request_id, CareRequestStatus.OPEN, owner.id)
    [record] = listed.items
    assert (record.user_id, record.request.id, record.tracking.status, record.tracking.identified_by_user_id) == (
        member.id,
        request_id,
        CareTrackingStatus.COMPLETED,
        owner.id,
    )

    async def cancel(services):
        await services.care.cancel_request(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)
        return await services.care.get_record(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id, user_id=member.id)

    record = await as_request(committed, cancel)
    assert record.request is None and record.tracking.status == CareTrackingStatus.COMPLETED
    assert await care_rows(committed, member) == (0, 1, 1)
    cancelled = await committed.session.fetchval(
        "SELECT status || ':' || (cancelled_at IS NOT NULL) || ':' || (acknowledged_at IS NOT NULL) FROM fellowship.care_request WHERE id = $1", request_id
    )
    assert cancelled == "cancelled:true:true"


@pytest.mark.asyncio
async def test_real_repository_clears_tracking_without_touching_request_and_recreate_starts_fresh(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member = await add_member(committed)
    fellowship_id = committed.fellowship_id

    request_id = await as_request(committed, submit(member, fellowship_id))
    assert await as_request(committed, acknowledge(owner, fellowship_id, member)) == owner.id
    assert await as_request(committed, track(owner, fellowship_id, member, "following_up")) == "following_up"
    assert await as_request(committed, clear_tracking(owner, fellowship_id, member)) is None
    assert await as_request(committed, clear_tracking(owner, fellowship_id, member)) is None

    async def read(services):
        return await services.care.get_record(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id, user_id=member.id)

    record = await as_request(committed, read)
    assert record.tracking is None
    assert (record.request.id, record.request.status, record.request.acknowledged_by_user_id) == (request_id, CareRequestStatus.OPEN, owner.id)
    assert await care_rows(committed, member) == (1, 1, 0)
    soft_deleted = await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.care_tracking WHERE is_deleted = true AND delete_reason = $3"
        " AND membership_id IN (SELECT id FROM fellowship.membership WHERE fellowship_id = $1 AND user_id = $2)",
        fellowship_id,
        member.id,
        CARE_TRACKING_CLEARED_REASON,
    )
    assert soft_deleted == 1

    assert await as_request(committed, track(owner, fellowship_id, member, "pending")) == "pending"
    again = await as_request(committed, read)
    assert again.tracking.status == CareTrackingStatus.PENDING and again.tracking.identified_by_user_id == owner.id
    assert again.request.id == request_id and again.request.acknowledged_by_user_id == owner.id
    assert await care_rows(committed, member) == (1, 1, 1)


@pytest.mark.asyncio
async def test_concurrent_submits_store_one_open_request(committed) -> None:
    await committed.fellowship_with_owner()
    member = await add_member(committed)

    outcomes = await asyncio.gather(*(as_request(committed, submit(member, committed.fellowship_id)) for _ in range(5)))

    assert len(set(outcomes)) == 1 and isinstance(outcomes[0], UUID)
    assert await care_rows(committed, member) == (1, 1, 0)


@pytest.mark.asyncio
async def test_concurrent_first_tracking_writes_store_one_row(committed) -> None:
    owner = await committed.fellowship_with_owner()
    admin = await add_member(committed, role="admin")
    member = await add_member(committed)

    outcomes = await asyncio.gather(
        as_request(committed, track(owner, committed.fellowship_id, member, "pending")),
        as_request(committed, track(admin, committed.fellowship_id, member, "following_up")),
    )

    assert set(outcomes) <= {"pending", "following_up"}
    assert await care_rows(committed, member) == (0, 0, 1)


@pytest.mark.asyncio
async def test_departure_racing_an_acknowledgement_leaves_no_reachable_care_and_a_rejoin_starts_clean(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member = await add_member(committed)
    fellowship_id = committed.fellowship_id
    await as_request(committed, submit(member, fellowship_id))

    async def leave(services):
        await services.departures.leave_fellowship(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)
        return "left"

    acknowledged, left = await asyncio.gather(as_request(committed, acknowledge(owner, fellowship_id, member)), as_request(committed, leave))

    assert left == "left"
    assert acknowledged in {owner.id, FellowshipErrorCode.MEMBER_NOT_FOUND.value}

    async def listed(services):
        return (await services.care.list_records(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id)).items

    assert await as_request(committed, listed) == []
    await committed.session.fetchval(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by)"
        " VALUES ($1, $2, 'member', now(), 'test', 'test') RETURNING id",
        fellowship_id,
        member.id,
    )

    async def mine(services):
        return (await services.care.get_my_request(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)).request

    assert await as_request(committed, mine) is None


@pytest.mark.asyncio
async def test_transfer_racing_a_group_leader_acknowledgement_never_lets_the_old_leader_act_afterwards(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader_a, leader_b, member = await add_member(committed), await add_member(committed), await add_member(committed)
    fellowship_id = committed.fellowship_id
    group_a = await create_group(committed, owner, leader_a, name="A")
    group_b = await create_group(committed, owner, leader_b, name="B")
    assert await as_group_request(committed, assign(owner, fellowship_id, group_a, member)) == group_a
    await as_request(committed, submit(member, fellowship_id))

    async def move(services):
        command = TransferGroupMemberCommand(fellowship_id=fellowship_id, user_id=member.id, group_id=group_b)
        return (await services.groups.transfer_member(auth_user_id=owner.auth_user_id, command=command)).group_id

    acknowledged, moved = await asyncio.gather(as_request(committed, acknowledge(leader_a, fellowship_id, member)), as_request(committed, move))

    assert moved == group_b
    assert acknowledged in {leader_a.id, FellowshipErrorCode.PERMISSION_DENIED.value}
    assert await as_request(committed, track(leader_a, fellowship_id, member, "pending")) == FellowshipErrorCode.PERMISSION_DENIED.value
    assert await as_request(committed, track(leader_b, fellowship_id, member, "pending")) == "pending"
