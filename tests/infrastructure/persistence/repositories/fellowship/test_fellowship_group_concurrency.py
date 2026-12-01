"""Group administration invariants on real PostgreSQL: capacity, one Group per member, and handover.

Each simulated request runs the real FellowshipGroupService on its own Session and commits afterwards,
as CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from uuid import UUID

import asyncpg
import pytest
import pytest_asyncio

from portal.application.fellowship.commands import AssignGroupMemberCommand, ChangeMemberRoleCommand, CreateGroupCommand, MemberFilter, TransferOwnershipCommand
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    missing = await session.fetchval(
        "SELECT to_regclass('fellowship.\"group\"') IS NULL"
        " OR NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'fellowship' AND table_name = 'membership' AND column_name = 'group_id')"
    )
    if missing:
        await session.close()
        pytest.skip("ROO-127 schema is not migrated yet (docs/migrations/roo-127-fellowship-groups-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


async def as_request(committed: Committed, call, *, max_group_members: int = 15):
    """Run one request on its own connection; return the result or the API error code."""
    session = await open_session_or_skip()
    service = FellowshipGroupService(
        end_user_repository=EndUsers(committed.end_users),
        fellowship_repository=FellowshipRepository(session),
        group_repository=FellowshipGroupRepository(session),
        capacity_settings=StubCapacitySettings(max_group_members=max_group_members),
    )
    try:
        try:
            outcome = await call(service)
        except ApiBaseException as error:
            outcome = error.error_code
        await session.commit()
        return outcome
    finally:
        await session.close()


async def add_member(committed: Committed, role: str = "member") -> EndUser:
    end_user = await committed.end_user()
    await committed.session.fetchval(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by)"
        " VALUES ($1, $2, $3, now(), 'test', 'test') RETURNING id",
        committed.fellowship_id,
        end_user.id,
        role,
    )
    return end_user


async def create_group(committed: Committed, manager: EndUser, leader: EndUser, name: str = "A") -> UUID:
    async def call(service):
        command = CreateGroupCommand(fellowship_id=committed.fellowship_id, name=name, leader_user_id=leader.id)
        return await service.create_group(auth_user_id=manager.auth_user_id, command=command)

    return (await as_request(committed, call)).id


def assign(manager: EndUser, fellowship_id: UUID, group_id: UUID, member: EndUser):
    async def call(service):
        command = AssignGroupMemberCommand(fellowship_id=fellowship_id, group_id=group_id, user_id=member.id)
        return (await service.assign_member(auth_user_id=manager.auth_user_id, command=command)).group_id

    return call


def change_role(manager: EndUser, fellowship_id: UUID, target: EndUser, role: str):
    async def call(service):
        command = ChangeMemberRoleCommand(fellowship_id=fellowship_id, user_id=target.id, role=role)
        return (await service.change_role(auth_user_id=manager.auth_user_id, command=command)).role.value

    return call


def transfer(owner: EndUser, fellowship_id: UUID, successor: EndUser):
    async def call(service):
        command = TransferOwnershipCommand(fellowship_id=fellowship_id, new_owner_user_id=successor.id)
        return (await service.transfer_ownership(auth_user_id=owner.auth_user_id, command=command)).owner.user_id

    return call


async def group_member_count(committed: Committed, group_id: UUID) -> int:
    return await committed.session.fetchval("SELECT count(*) FROM fellowship.membership WHERE group_id = $1 AND is_deleted = false", group_id)


@pytest.mark.asyncio
async def test_real_repository_reads_groups_and_members_through_the_service(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, member = await add_member(committed), await add_member(committed)
    group_id = await create_group(committed, owner, leader, name="Young adults")
    assert await as_request(committed, assign(owner, committed.fellowship_id, group_id, member)) == group_id

    async def read(service):
        group = await service.get_group(auth_user_id=member.auth_user_id, fellowship_id=committed.fellowship_id, group_id=group_id)
        unassigned = await service.list_members(
            auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, member_filter=MemberFilter(unassigned=True)
        )
        # ROO-190: a Member's directory is their own Group, so the unassigned Owner is outside it.
        member_view = await service.list_members(auth_user_id=member.auth_user_id, fellowship_id=committed.fellowship_id, member_filter=MemberFilter())
        groups = await service.list_groups(auth_user_id=member.auth_user_id, fellowship_id=committed.fellowship_id, name="young", status="active")
        return group, unassigned, member_view, groups

    group, unassigned, member_view, groups = await as_request(committed, read)

    assert (group.name, group.member_count, [item.user_id for item in group.leaders]) == ("Young adults", 2, [leader.id])
    assert {(item.user_id, item.role.value, item.is_group_leader) for item in group.members} == {
        (leader.id, "group_leader", True),
        (member.id, "member", False),
    }
    assert [item.user_id for item in unassigned.items] == [owner.id]
    assert (member_view.visible_scope.value, {item.user_id for item in member_view.items}) == ("group", {leader.id, member.id})
    assert [item.id for item in groups.items] == [group_id]


@pytest.mark.asyncio
async def test_concurrent_assignments_cannot_overfill_the_final_group_place(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, first, second = await add_member(committed), await add_member(committed), await add_member(committed)
    group_id = await create_group(committed, owner, leader)

    outcomes = await asyncio.gather(
        as_request(committed, assign(owner, committed.fellowship_id, group_id, first), max_group_members=2),
        as_request(committed, assign(owner, committed.fellowship_id, group_id, second), max_group_members=2),
    )

    assert sorted(map(str, outcomes)) == sorted([str(group_id), FellowshipErrorCode.GROUP_FULL.value])
    assert await group_member_count(committed, group_id) == 2


@pytest.mark.asyncio
async def test_concurrent_assignments_of_one_member_to_two_groups_keep_one_group(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader_a, leader_b, member = await add_member(committed), await add_member(committed), await add_member(committed)
    group_a = await create_group(committed, owner, leader_a, name="A")
    group_b = await create_group(committed, owner, leader_b, name="B")

    outcomes = await asyncio.gather(
        as_request(committed, assign(owner, committed.fellowship_id, group_a, member)),
        as_request(committed, assign(owner, committed.fellowship_id, group_b, member)),
    )

    assert FellowshipErrorCode.MEMBER_ALREADY_GROUPED.value in outcomes
    stored = await committed.session.fetchval("SELECT group_id FROM fellowship.membership WHERE user_id = $1", member.id)
    assert stored in {group_a, group_b} and stored in outcomes


@pytest.mark.asyncio
async def test_concurrent_demotions_keep_a_group_leader(committed) -> None:
    owner = await committed.fellowship_with_owner()
    first, second = await add_member(committed), await add_member(committed)
    group_id = await create_group(committed, owner, first)
    await as_request(committed, assign(owner, committed.fellowship_id, group_id, second))
    assert await as_request(committed, change_role(owner, committed.fellowship_id, second, "group_leader")) == "group_leader"

    outcomes = await asyncio.gather(
        as_request(committed, change_role(owner, committed.fellowship_id, first, "member")),
        as_request(committed, change_role(owner, committed.fellowship_id, second, "member")),
    )

    assert sorted(outcomes) == sorted(["member", FellowshipErrorCode.LAST_GROUP_LEADER.value])
    leaders = await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.membership WHERE group_id = $1 AND role IN ('owner', 'admin', 'group_leader')", group_id
    )
    assert leaders == 1


@pytest.mark.asyncio
async def test_concurrent_ownership_transfers_leave_exactly_one_owner(committed) -> None:
    owner = await committed.fellowship_with_owner()
    first, second = await add_member(committed), await add_member(committed)

    outcomes = await asyncio.gather(
        as_request(committed, transfer(owner, committed.fellowship_id, first)), as_request(committed, transfer(owner, committed.fellowship_id, second))
    )

    assert FellowshipErrorCode.PERMISSION_DENIED.value in outcomes
    owners = await committed.session.fetchvals(
        "SELECT user_id FROM fellowship.membership WHERE fellowship_id = $1 AND role = 'owner' AND is_deleted = false", committed.fellowship_id
    )
    assert len(owners) == 1 and owners[0] in outcomes
    former = await committed.session.fetchval("SELECT role FROM fellowship.membership WHERE user_id = $1", owner.id)
    assert former == "admin"


@pytest.mark.asyncio
async def test_schema_refuses_a_group_leader_without_a_group(committed) -> None:
    await committed.fellowship_with_owner()
    member = await add_member(committed)

    with pytest.raises(asyncpg.CheckViolationError):
        await committed.session.execute("UPDATE fellowship.membership SET role = 'group_leader' WHERE user_id = $1", member.id)


@pytest.mark.asyncio
async def test_schema_refuses_a_group_from_another_fellowship(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member = await add_member(committed)
    await create_group(committed, owner, owner)
    other_fellowship = await committed.session.fetchval(
        "INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Other', 'test', 'test') RETURNING id"
    )
    try:
        foreign_group = await committed.session.fetchval(
            "INSERT INTO fellowship.\"group\" (fellowship_id, name, created_by, updated_by) VALUES ($1, 'Foreign', 'test', 'test') RETURNING id",
            other_fellowship,
        )

        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await committed.session.execute("UPDATE fellowship.membership SET group_id = $1 WHERE user_id = $2", foreign_group, member.id)
    finally:
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", other_fellowship)
