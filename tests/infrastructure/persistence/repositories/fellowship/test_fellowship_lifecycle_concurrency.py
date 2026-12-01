"""Departure, removal, reentry, transfer, archive, and dissolution on real PostgreSQL (ROO-129).

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest

from portal.application.fellowship.commands import IssueInvitationCommand, JoinByInvitationCommand, TransferGroupMemberCommand
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.persistence.repositories.app.end_user_repository import PreferencesRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_invitation_name
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member, assign, committed, create_group

__all__ = ["committed"]


async def as_request(committed: Committed, call, *, max_group_members: int = 15):
    """Run one request on its own connection with every Fellowship service; return the result or the API error code."""
    session = await open_session_or_skip()
    end_users = EndUsers(committed.end_users)
    fellowships, groups, admission = FellowshipRepository(session), FellowshipGroupRepository(session), FellowshipAdmissionRepository(session)
    capacity = StubCapacitySettings(max_group_members=max_group_members)
    services = SimpleNamespace(
        groups=FellowshipGroupService(end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=capacity),
        departures=FellowshipDepartureService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            admission_repository=admission,
            primary_fellowship_store=PrimaryFellowshipStore(PreferencesRepository(session)),
        ),
        admission=FellowshipAdmissionService(
            end_user_repository=end_users, fellowship_repository=fellowships, admission_repository=admission, capacity_settings=capacity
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


def on_groups(call):
    return lambda services: call(services.groups)


def leave(end_user: EndUser, fellowship_id: UUID):
    async def call(services):
        await services.departures.leave_fellowship(auth_user_id=end_user.auth_user_id, fellowship_id=fellowship_id)
        return "left"

    return call


def remove(manager: EndUser, fellowship_id: UUID, target: EndUser):
    async def call(services):
        await services.departures.remove_member(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, user_id=target.id)
        return "removed"

    return call


def move(manager: EndUser, fellowship_id: UUID, target: EndUser, group_id: UUID | None):
    async def call(services):
        command = TransferGroupMemberCommand(fellowship_id=fellowship_id, user_id=target.id, group_id=group_id)
        return (await services.groups.transfer_member(auth_user_id=manager.auth_user_id, command=command)).group_id

    return call


def archive(manager: EndUser, fellowship_id: UUID, group_id: UUID):
    async def call(services):
        return (await services.groups.archive_group(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, group_id=group_id)).status.value

    return call


def join(end_user: EndUser, token: str):
    async def call(services):
        command = JoinByInvitationCommand(token=token, covenant_accepted=True)
        return (await services.admission.join_by_invitation(auth_user_id=end_user.auth_user_id, command=command)).outcome.value

    return call


async def invite(committed: Committed, owner: EndUser, policy: str = "direct") -> str:
    await skip_unless_invitation_name(committed.session)

    async def call(services):
        command = IssueInvitationCommand(fellowship_id=committed.fellowship_id, admission_policy=policy, name=f"{policy} invite")
        return (await services.admission.issue_invitation(auth_user_id=owner.auth_user_id, command=command)).token

    return await as_request(committed, call)


async def with_preferences(committed: Committed, end_user: EndUser, primary_fellowship_id: UUID | None) -> None:
    await committed.session.fetchval(
        "INSERT INTO app.user_preferences (user_id, display_name, primary_fellowship_id, created_by, updated_by)"
        " VALUES ($1, 'Test', $2, 'test', 'test') RETURNING id",
        end_user.id,
        primary_fellowship_id,
    )


async def memberships(committed: Committed, end_user: EndUser) -> list[tuple]:
    rows = await committed.session.fetch(
        "SELECT role, group_id, is_deleted, delete_reason FROM fellowship.membership WHERE fellowship_id = $1 AND user_id = $2 ORDER BY created_at",
        committed.fellowship_id,
        end_user.id,
    )
    return [tuple(row.values()) for row in rows]


@pytest.mark.asyncio
async def test_leaving_keeps_the_ended_row_and_rejoining_adds_an_unassigned_membership(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, member = await add_member(committed), await add_member(committed)
    group_id = await create_group(committed, owner, leader)
    await as_request(committed, on_groups(assign(owner, committed.fellowship_id, group_id, member)))
    await with_preferences(committed, member, committed.fellowship_id)
    token = await invite(committed, owner)

    assert await as_request(committed, leave(member, committed.fellowship_id)) == "left"
    assert await as_request(committed, join(member, token)) == "admitted"

    assert await memberships(committed, member) == [("member", group_id, True, "left"), ("member", None, False, None)]
    primary = await committed.session.fetchval("SELECT primary_fellowship_id FROM app.user_preferences WHERE user_id = $1", member.id)
    assert primary is None


@pytest.mark.asyncio
async def test_removal_restricts_reentry_until_lifted(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member = await add_member(committed)
    token = await invite(committed, owner)

    assert await as_request(committed, remove(owner, committed.fellowship_id, member)) == "removed"
    assert await as_request(committed, join(member, token)) == FellowshipErrorCode.REENTRY_RESTRICTED.value

    async def listed(services):
        return await services.departures.list_reentry_restrictions(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id)

    restrictions = await as_request(committed, listed)
    assert [(item.user_id, item.restricted_by_user_id) for item in restrictions.items] == [(member.id, owner.id)]

    async def lift(services):
        await services.departures.lift_reentry_restriction(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, user_id=member.id)
        return "lifted"

    assert await as_request(committed, lift) == "lifted"
    assert await as_request(committed, lift) == FellowshipErrorCode.REENTRY_RESTRICTION_NOT_FOUND.value
    assert await as_request(committed, join(member, token)) == "admitted"
    assert [row[2:] for row in await memberships(committed, member)] == [(True, "removed"), (False, None)]


@pytest.mark.asyncio
async def test_concurrent_departures_of_two_group_leaders_keep_one(committed) -> None:
    owner = await committed.fellowship_with_owner()
    first, second = await add_member(committed), await add_member(committed)
    group_id = await create_group(committed, owner, first)
    await as_request(committed, on_groups(assign(owner, committed.fellowship_id, group_id, second)))
    # fetchval autocommits; execute() would open a transaction and hold the row lock for the whole test.
    await committed.session.fetchval("UPDATE fellowship.membership SET role = 'group_leader' WHERE user_id = $1 RETURNING id", second.id)

    outcomes = await asyncio.gather(as_request(committed, leave(first, committed.fellowship_id)), as_request(committed, leave(second, committed.fellowship_id)))

    assert sorted(outcomes) == sorted(["left", FellowshipErrorCode.LAST_GROUP_LEADER.value])
    leaders = await committed.session.fetchval("SELECT count(*) FROM fellowship.membership WHERE group_id = $1 AND is_deleted = false", group_id)
    assert leaders == 1


@pytest.mark.asyncio
async def test_concurrent_transfers_cannot_overfill_the_final_group_place(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader_a, leader_b, first, second = [await add_member(committed) for _ in range(4)]
    group_a = await create_group(committed, owner, leader_a, name="A")
    group_b = await create_group(committed, owner, leader_b, name="B")
    for member in (first, second):
        await as_request(committed, on_groups(assign(owner, committed.fellowship_id, group_a, member)))

    outcomes = await asyncio.gather(
        as_request(committed, move(owner, committed.fellowship_id, first, group_b), max_group_members=2),
        as_request(committed, move(owner, committed.fellowship_id, second, group_b), max_group_members=2),
    )

    assert sorted(map(str, outcomes)) == sorted([str(group_b), FellowshipErrorCode.GROUP_FULL.value])
    assert await committed.session.fetchval("SELECT count(*) FROM fellowship.membership WHERE group_id = $1 AND is_deleted = false", group_b) == 2


@pytest.mark.asyncio
async def test_archive_releases_everyone_and_a_racing_assignment_never_lands_in_it(committed) -> None:
    owner = await committed.fellowship_with_owner()
    admin, leader, member, newcomer = (
        await add_member(committed, "admin"),
        await add_member(committed),
        await add_member(committed),
        await add_member(committed),
    )
    group_id = await create_group(committed, owner, leader)
    for person in (admin, member):
        await as_request(committed, on_groups(assign(owner, committed.fellowship_id, group_id, person)))

    outcomes = await asyncio.gather(
        as_request(committed, archive(owner, committed.fellowship_id, group_id)),
        as_request(committed, on_groups(assign(owner, committed.fellowship_id, group_id, newcomer))),
    )

    assert outcomes[0] == "archived"
    assert outcomes[1] in {FellowshipErrorCode.GROUP_ARCHIVED.value, group_id}
    assert await committed.session.fetchval("SELECT count(*) FROM fellowship.membership WHERE group_id = $1 AND is_deleted = false", group_id) == 0
    roles = await committed.session.fetch(
        "SELECT user_id, role FROM fellowship.membership WHERE user_id = ANY($1::uuid[]) AND is_deleted = false", [admin.id, leader.id, member.id]
    )
    assert {row["user_id"]: row["role"] for row in roles} == {admin.id: "admin", leader.id: "member", member.id: "member"}
    assert await committed.session.fetchval('SELECT archived_at IS NOT NULL FROM fellowship."group" WHERE id = $1', group_id)


@pytest.mark.asyncio
async def test_dissolution_ends_memberships_cancels_applications_and_clears_primary(committed) -> None:
    owner = await committed.fellowship_with_owner()
    member, applicant = await add_member(committed), await committed.end_user()
    await with_preferences(committed, member, committed.fellowship_id)
    token = await invite(committed, owner, "approval")
    assert await as_request(committed, join(applicant, token)) == "pending_approval"

    async def dissolve(services):
        await services.departures.dissolve_fellowship(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id)
        return "dissolved"

    assert await as_request(committed, dissolve) == "dissolved"

    assert await committed.session.fetchval("SELECT is_deleted FROM fellowship.fellowship WHERE id = $1", committed.fellowship_id)
    reasons = await committed.session.fetchvals("SELECT DISTINCT delete_reason FROM fellowship.membership WHERE fellowship_id = $1", committed.fellowship_id)
    assert reasons == ["dissolved"]
    statuses = await committed.session.fetchvals("SELECT status FROM fellowship.application WHERE fellowship_id = $1", committed.fellowship_id)
    assert statuses == ["cancelled"]
    assert await committed.session.fetchval("SELECT primary_fellowship_id FROM app.user_preferences WHERE user_id = $1", member.id) is None
    assert await as_request(committed, join(applicant, token)) == FellowshipErrorCode.INVITATION_NOT_FOUND.value
    assert await as_request(committed, dissolve) == FellowshipErrorCode.NOT_FOUND.value
