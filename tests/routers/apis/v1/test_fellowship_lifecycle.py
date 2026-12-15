"""HTTP seam for departure, removal, reentry, Group transfer/archive, and dissolution (ROO-129).

Runs the real Group, departure, admission, and Fellowship services over shared in-memory persistence,
so a lifecycle change made through one route is what the next route sees.
"""

from datetime import datetime
from uuid import UUID, uuid4

import pytest

from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_service import FellowshipService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import ApplicationStatus, FellowshipErrorCode, FellowshipRole, MembershipEndReason
from portal.domain.fellowship.entities import FellowshipReentryRestriction
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship as fellowship_router_module
from portal.routers.apis.v1 import fellowship_admission as admission_router_module
from portal.routers.apis.v1 import fellowship_departure as departure_router_module
from portal.routers.apis.v1.fellowship import list_fellowships, set_primary_fellowship
from portal.routers.apis.v1.fellowship_admission import issue_invitation, join_by_invitation, resolve_invitation
from portal.routers.apis.v1.fellowship_departure import (
    dissolve_fellowship,
    leave_fellowship,
    lift_reentry_restriction,
    list_reentry_restrictions,
    remove_member,
)
from portal.routers.apis.v1.fellowship_groups import archive_group, transfer_group_member
from portal.serializers.apis.v1.fellowship import SetPrimaryFellowshipRequest
from portal.serializers.apis.v1.fellowship_admission import IssueInvitationRequest, JoinByInvitationRequest
from portal.serializers.apis.v1.fellowship_groups import TransferGroupMemberRequest
from tests.application.fellowship.test_fellowship_service import StubPrimaryStore
from tests.routers.apis.v1.test_fellowship_admission import StubAdmissionRepository
from tests.routers.apis.v1.test_fellowship_groups import START, LockingFellowships, StubGroupRepository, expect_error
from tests.routers.apis.v1.test_fellowship_groups import World as GroupWorld


class EndingFellowships(LockingFellowships):
    """Memberships that can end; ended rows leave the active map, as soft-deleted rows leave every query."""

    def __init__(self):
        super().__init__()
        self.ended: list[tuple[UUID, UUID, MembershipEndReason]] = []

    async def end_membership(self, *, membership_id: UUID, reason: MembershipEndReason) -> None:
        for key, item in list(self.memberships.items()):
            if item.id == membership_id:
                del self.memberships[key]
                self.ended.append((item.fellowship_id, item.user_id, reason))
                return

    async def dissolve_fellowship(self, fellowship_id: UUID) -> None:
        for key, item in list(self.memberships.items()):
            if item.fellowship_id == fellowship_id:
                del self.memberships[key]
                self.ended.append((item.fellowship_id, item.user_id, MembershipEndReason.DISSOLVED))
        del self.fellowships[fellowship_id]


class ArchivingGroups(StubGroupRepository):
    async def archive_group(self, *, group_id: UUID, archived_at: datetime) -> None:
        self.groups[group_id] = self.groups[group_id].model_copy(update={"archived_at": archived_at})

    async def release_group_members(self, group_id: UUID) -> None:
        for key, item in list(self.fellowships.memberships.items()):
            if item.group_id == group_id:
                role = FellowshipRole.MEMBER if item.role == FellowshipRole.GROUP_LEADER else item.role
                self.fellowships.memberships[key] = item.model_copy(update={"role": role, "group_id": None})


class RestrictingAdmission(StubAdmissionRepository):
    def __init__(self, groups: StubGroupRepository):
        super().__init__(groups.fellowships)
        self.groups = groups
        self.rows: dict[tuple[UUID, UUID], FellowshipReentryRestriction] = {}

    async def insert_reentry_restriction(self, payload: dict) -> None:
        restriction = FellowshipReentryRestriction.model_validate(payload)
        self.rows[(restriction.fellowship_id, restriction.user_id)] = restriction
        self.restrictions.add((restriction.fellowship_id, restriction.user_id))

    async def list_reentry_restrictions(self, fellowship_id: UUID):
        return [
            item.model_copy(update={"display_name": self.groups.display_names.get(item.user_id)})
            for key, item in self.rows.items()
            if key[0] == fellowship_id and key in self.restrictions
        ]

    async def lift_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID, lifted_at: datetime, lifted_by_user_id: UUID) -> bool:
        if (fellowship_id, user_id) not in self.restrictions:
            return False
        self.restrictions.discard((fellowship_id, user_id))
        return True

    async def cancel_pending_applications(self, *, fellowship_id: UUID, decided_at: datetime) -> None:
        for application_id, item in list(self.applications.items()):
            if item.fellowship_id == fellowship_id and item.status == ApplicationStatus.PENDING:
                self.applications[application_id] = item.model_copy(update={"status": ApplicationStatus.CANCELLED, "decided_at": decided_at})


class ClearingPrimaryStore(StubPrimaryStore):
    async def clear_primary_fellowship(self, *, fellowship_id: UUID, user_id: UUID | None = None) -> None:
        for owner_id, primary_id in list(self.primary_by_user.items()):
            if primary_id == fellowship_id and (user_id is None or owner_id == user_id):
                self.primary_by_user[owner_id] = None


class World(GroupWorld):
    """Group world plus departure, admission, and Fellowship-list routes over the same rows."""

    def __init__(self, monkeypatch, *, max_group_members: int = 15):
        super().__init__(monkeypatch, max_group_members=max_group_members)
        fellowships = EndingFellowships()
        fellowships.fellowships = self.fellowships.fellowships
        fellowships.memberships = self.fellowships.memberships
        fellowships.groups = self.fellowships.groups
        self.fellowships = fellowships
        groups = ArchivingGroups(fellowships)
        groups.display_names = self.groups.display_names
        self.groups = groups
        self.admission = RestrictingAdmission(groups)
        self.primary = ClearingPrimaryStore()
        self.service = FellowshipGroupService(
            end_user_repository=self.end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=self.capacity, clock=lambda: START
        )
        self.departures = FellowshipDepartureService(
            end_user_repository=self.end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            admission_repository=self.admission,
            primary_fellowship_store=self.primary,
            clock=lambda: START,
        )
        tokens = iter(f"token-{index}" for index in range(1000))
        self.admissions = FellowshipAdmissionService(
            end_user_repository=self.end_users,
            fellowship_repository=fellowships,
            admission_repository=self.admission,
            capacity_settings=self.capacity,
            clock=lambda: START,
            token_factory=lambda: next(tokens),
        )
        self.fellowship_service = FellowshipService(
            end_user_repository=self.end_users,
            fellowship_repository=fellowships,
            capacity_settings=self.capacity,
            primary_fellowship_store=self.primary,
            clock=lambda: START,
        )

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        for module in (departure_router_module, admission_router_module, fellowship_router_module):
            self.monkeypatch.setattr(module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    def in_fellowship(self, end_user: EndUser, fellowship_id: UUID | None = None) -> bool:
        return (fellowship_id or self.fellowship_id, end_user.id) in self.fellowships.memberships

    async def leave(self, actor: EndUser, fellowship_id: UUID | None = None) -> None:
        self.act_as(actor)
        await leave_fellowship(fellowship_id=fellowship_id or self.fellowship_id, departure_service=self.departures)

    async def remove(self, actor: EndUser, target: EndUser, fellowship_id: UUID | None = None) -> None:
        self.act_as(actor)
        await remove_member(fellowship_id=fellowship_id or self.fellowship_id, user_id=target.id, departure_service=self.departures)

    async def restrictions(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await list_reentry_restrictions(fellowship_id=fellowship_id or self.fellowship_id, departure_service=self.departures)
        return response.model_dump(mode="json", by_alias=True)

    async def lift(self, actor: EndUser, target: EndUser, fellowship_id: UUID | None = None) -> None:
        self.act_as(actor)
        await lift_reentry_restriction(fellowship_id=fellowship_id or self.fellowship_id, user_id=target.id, departure_service=self.departures)

    async def dissolve(self, actor: EndUser, fellowship_id: UUID | None = None) -> None:
        self.act_as(actor)
        await dissolve_fellowship(fellowship_id=fellowship_id or self.fellowship_id, departure_service=self.departures)

    async def move(self, actor: EndUser, target: EndUser, group_id: str | None, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await transfer_group_member(
            fellowship_id=fellowship_id or self.fellowship_id,
            user_id=target.id,
            request=TransferGroupMemberRequest(group_id=None if group_id is None else UUID(group_id)),
            group_service=self.service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def archive_group(self, actor: EndUser, group_id: str, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await archive_group(fellowship_id=fellowship_id or self.fellowship_id, group_id=UUID(group_id), group_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def invite(self, actor: EndUser, policy: str = "direct") -> str:
        self.act_as(actor)
        response = await issue_invitation(
            fellowship_id=self.fellowship_id,
            request=IssueInvitationRequest(admission_policy=policy, name="Lifecycle invitation"),
            admission_service=self.admissions,
        )
        return response.token

    async def join(self, actor: EndUser, token: str):
        self.act_as(actor)
        response = await join_by_invitation(token=token, request=JoinByInvitationRequest(covenant_accepted=True), admission_service=self.admissions)
        return response.model_dump(mode="json", by_alias=True)

    async def resolve(self, actor: EndUser, token: str):
        self.act_as(actor)
        response = await resolve_invitation(token=token, admission_service=self.admissions)
        return response.model_dump(mode="json", by_alias=True)

    async def my_fellowships(self, actor: EndUser):
        self.act_as(actor)
        response = await list_fellowships(fellowship_service=self.fellowship_service)
        return response.model_dump(mode="json", by_alias=True)

    async def choose_primary(self, actor: EndUser, fellowship_id: UUID | None):
        self.act_as(actor)
        response = await set_primary_fellowship(request=SetPrimaryFellowshipRequest(fellowship_id=fellowship_id), fellowship_service=self.fellowship_service)
        return response.model_dump(mode="json", by_alias=True)

    async def grouped(self, leader: EndUser, *members: EndUser, name: str = "A") -> str:
        group_id = (await self.create_group(self.owner, name, leader))["id"]
        for member in members:
            await self.assign(self.owner, group_id, member)
        return group_id


# --- Leaving ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_leaves_and_loses_every_fellowship_read(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await world.leave(member)

    assert not world.in_fellowship(member)
    assert world.fellowships.ended == [(world.fellowship_id, member.id, MembershipEndReason.LEFT)]
    await expect_error(world.members(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.groups_list(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.leave(member), 403, FellowshipErrorCode.NOT_MEMBER)


@pytest.mark.asyncio
async def test_voluntary_departure_creates_no_restriction_and_rejoining_starts_unassigned(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader, member)
    token = await world.invite(world.owner)

    await world.leave(member)
    assert (await world.resolve(member, token))["viewerState"] == "can_join"
    joined = await world.join(member, token)

    assert joined["outcome"] == "admitted"
    rejoined = world.membership_of(member)
    assert (rejoined.role, rejoined.group_id) == (FellowshipRole.MEMBER, None)
    assert (await world.restrictions(world.owner))["items"] == []


@pytest.mark.asyncio
async def test_rejoining_does_not_restore_a_former_group_leader_role(monkeypatch) -> None:
    world = World(monkeypatch)
    first, second = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(first, second)
    await world.change_role(world.owner, second, "group_leader")
    token = await world.invite(world.owner)

    await world.leave(second)
    await world.join(second, token)

    assert (world.membership_of(second).role, world.membership_of(second).group_id) == (FellowshipRole.MEMBER, None)
    assert [item["userId"] for item in (await world.group(world.owner, group_id))["leaders"]] == [str(first.id)]


@pytest.mark.asyncio
async def test_sole_owner_cannot_leave_without_transfer_or_dissolution(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)

    await expect_error(world.leave(world.owner), 409, FellowshipErrorCode.SOLE_OWNER)
    assert world.in_fellowship(world.owner)

    await world.transfer(world.owner, admin)
    await world.leave(world.owner)
    assert not world.in_fellowship(world.owner)


@pytest.mark.asyncio
async def test_last_group_leader_cannot_leave_an_operating_group(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader, member)

    await expect_error(world.leave(leader), 409, FellowshipErrorCode.LAST_GROUP_LEADER)
    assert world.in_fellowship(leader)

    await world.change_role(world.owner, member, "group_leader")
    await world.leave(leader)
    assert not world.in_fellowship(leader)


@pytest.mark.asyncio
async def test_owner_or_admin_leading_a_group_is_also_guarded_as_its_last_leader(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    await world.grouped(admin)

    await expect_error(world.leave(admin), 409, FellowshipErrorCode.LAST_GROUP_LEADER)


@pytest.mark.asyncio
async def test_leaving_clears_the_primary_fellowship_only_when_it_pointed_here(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    leaver = world.member_with_role(FellowshipRole.MEMBER)
    world.fellowships.memberships[(other_fellowship, leaver.id)] = world.membership_of(leaver).model_copy(
        update={"id": uuid4(), "fellowship_id": other_fellowship}
    )
    stays_primary = world.member_with_role(FellowshipRole.MEMBER)
    world.primary.primary_by_user[leaver.id] = world.fellowship_id
    world.primary.primary_by_user[stays_primary.id] = other_fellowship

    await world.leave(leaver)
    await world.leave(stays_primary)

    listing = await world.my_fellowships(leaver)
    assert listing["primaryFellowshipId"] is None
    assert [item["id"] for item in listing["items"]] == [str(other_fellowship)]
    assert world.primary.primary_by_user[stays_primary.id] == other_fellowship


@pytest.mark.asyncio
async def test_a_departed_fellowship_cannot_be_chosen_as_primary_and_the_choice_takes_the_fellowship_lock(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.choose_primary(member, world.fellowship_id)
    world.fellowships.locks.clear()

    await world.remove(world.owner, member)

    await expect_error(world.choose_primary(member, world.fellowship_id), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.fellowships.locks == [world.fellowship_id, world.fellowship_id]
    assert (await world.my_fellowships(member))["primaryFellowshipId"] is None


@pytest.mark.asyncio
async def test_leaving_is_scoped_to_the_named_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    outsider = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=other_fellowship)

    await expect_error(world.leave(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.in_fellowship(outsider, other_fellowship)


# --- Removal and reentry restriction ------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_removes_member_who_cannot_reenter_until_the_restriction_is_lifted(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    world.primary.primary_by_user[member.id] = world.fellowship_id
    token = await world.invite(admin)

    await world.remove(admin, member)

    assert not world.in_fellowship(member)
    assert world.fellowships.ended == [(world.fellowship_id, member.id, MembershipEndReason.REMOVED)]
    assert world.primary.primary_by_user[member.id] is None
    await expect_error(world.members(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.groups_list(member), 403, FellowshipErrorCode.NOT_MEMBER)
    restrictions = (await world.restrictions(world.owner))["items"]
    assert [(item["userId"], item["displayName"], item["restrictedByUserId"]) for item in restrictions] == [(str(member.id), "Mark", str(admin.id))]
    assert restrictions[0]["restrictedAt"].startswith("2026-11-28T12:00:00")
    assert (await world.resolve(member, token))["viewerState"] == "reentry_restricted"
    await expect_error(world.join(member, token), 409, FellowshipErrorCode.REENTRY_RESTRICTED)

    await world.lift(world.owner, member)

    assert (await world.restrictions(admin))["items"] == []
    assert (await world.join(member, token))["outcome"] == "admitted"
    assert (world.membership_of(member).role, world.membership_of(member).group_id) == (FellowshipRole.MEMBER, None)


@pytest.mark.asyncio
async def test_lifting_a_restriction_that_does_not_exist_is_not_found(monkeypatch) -> None:
    world = World(monkeypatch)
    stranger = world.end_users.add()

    await expect_error(world.lift(world.owner, stranger), 404, FellowshipErrorCode.REENTRY_RESTRICTION_NOT_FOUND)


@pytest.mark.asyncio
async def test_group_leaders_and_members_cannot_remove_or_manage_restrictions(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader, member)
    removed = world.member_with_role(FellowshipRole.MEMBER)
    await world.remove(world.owner, removed)

    for actor in (leader, member):
        await expect_error(world.remove(actor, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.restrictions(actor), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.lift(actor, removed), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert world.in_fellowship(member)


@pytest.mark.asyncio
async def test_only_the_owner_removes_an_admin_and_nobody_removes_the_owner_or_themselves(monkeypatch) -> None:
    world = World(monkeypatch)
    first_admin, second_admin = world.member_with_role(FellowshipRole.ADMIN), world.member_with_role(FellowshipRole.ADMIN)

    await expect_error(world.remove(first_admin, second_admin), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.remove(first_admin, world.owner), 409, FellowshipErrorCode.SOLE_OWNER)
    await expect_error(world.remove(first_admin, first_admin), 403, FellowshipErrorCode.SELF_REMOVAL)

    await world.remove(world.owner, second_admin)
    assert not world.in_fellowship(second_admin)


@pytest.mark.asyncio
async def test_removing_the_last_group_leader_of_an_operating_group_is_refused(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader)

    await expect_error(world.remove(world.owner, leader), 409, FellowshipErrorCode.LAST_GROUP_LEADER)

    await world.archive_group(world.owner, group_id)
    await world.remove(world.owner, leader)
    assert not world.in_fellowship(leader)


@pytest.mark.asyncio
async def test_removal_and_restrictions_never_cross_fellowships(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    outsider = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=other_fellowship)
    local = world.member_with_role(FellowshipRole.MEMBER)
    await world.remove(world.owner, local)

    await expect_error(world.remove(world.owner, outsider), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    await expect_error(world.remove(other_owner, local), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.restrictions(other_owner), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.lift(other_owner, local, fellowship_id=world.fellowship_id), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.lift(other_owner, local, fellowship_id=other_fellowship), 404, FellowshipErrorCode.REENTRY_RESTRICTION_NOT_FOUND)
    assert (await world.restrictions(other_owner, fellowship_id=other_fellowship))["items"] == []
    assert world.in_fellowship(outsider, other_fellowship)


# --- Group transfer -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_transfers_a_member_between_groups(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    first_leader, second_leader = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    member = world.member_with_role(FellowshipRole.MEMBER)
    old_group = await world.grouped(first_leader, member, name="Old")
    new_group = await world.grouped(second_leader, name="New")

    moved = await world.move(admin, member, new_group)

    assert (moved["groupId"], moved["groupName"], moved["role"]) == (new_group, "New", "member")
    assert (await world.group(admin, old_group))["memberCount"] == 1
    assert (await world.group(admin, new_group))["memberCount"] == 2


@pytest.mark.asyncio
async def test_transferring_a_group_leader_makes_them_a_member_of_the_new_group(monkeypatch) -> None:
    world = World(monkeypatch)
    first, second, other_leader = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    old_group = await world.grouped(first, second, name="Old")
    await world.change_role(world.owner, second, "group_leader")
    new_group = await world.grouped(other_leader, name="New")

    moved = await world.move(world.owner, second, new_group)

    assert (moved["role"], moved["isGroupLeader"]) == ("member", False)
    assert [item["userId"] for item in (await world.group(world.owner, old_group))["leaders"]] == [str(first.id)]


@pytest.mark.asyncio
async def test_admin_keeps_their_role_and_leads_the_group_they_move_into(monkeypatch) -> None:
    world = World(monkeypatch)
    admin, leader, other_leader = world.member_with_role(FellowshipRole.ADMIN), *(world.member_with_role(FellowshipRole.MEMBER) for _ in range(2))
    old_group = await world.grouped(leader, name="Old")
    await world.assign(world.owner, old_group, admin)
    new_group = await world.grouped(other_leader, name="New")

    moved = await world.move(world.owner, admin, new_group)

    assert (moved["role"], moved["isGroupLeader"], moved["groupId"]) == ("admin", True, new_group)


@pytest.mark.asyncio
async def test_transfer_to_no_group_makes_an_unassigned_member(monkeypatch) -> None:
    world = World(monkeypatch)
    first, second = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(first, second)
    await world.change_role(world.owner, second, "group_leader")

    moved = await world.move(world.owner, second, None)

    assert (moved["groupId"], moved["role"]) == (None, "member")
    assert [item["userId"] for item in (await world.members(world.owner, unassigned=True))["items"]] == [str(world.owner.id), str(second.id)]


@pytest.mark.asyncio
async def test_transfer_keeps_the_last_group_leader_capacity_and_archive_guards(monkeypatch) -> None:
    world = World(monkeypatch, max_group_members=2)
    first_leader, second_leader, member, extra = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(4))
    old_group = await world.grouped(first_leader, member, name="Old")
    full_group = await world.grouped(second_leader, extra, name="Full")
    retired_leader = world.member_with_role(FellowshipRole.MEMBER)
    retired = await world.grouped(retired_leader, name="Retired")
    await world.archive_group(world.owner, retired)

    await expect_error(world.move(world.owner, first_leader, None), 409, FellowshipErrorCode.LAST_GROUP_LEADER)
    await expect_error(world.move(world.owner, member, full_group), 409, FellowshipErrorCode.GROUP_FULL)
    await expect_error(world.move(world.owner, member, retired), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    assert world.membership_of(member).group_id == UUID(old_group)


@pytest.mark.asyncio
async def test_transfer_to_the_current_group_changes_nothing(monkeypatch) -> None:
    world = World(monkeypatch, max_group_members=2)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader, member)

    assert (await world.move(world.owner, member, group_id))["groupId"] == group_id
    assert (await world.move(world.owner, leader, group_id))["role"] == "group_leader"


@pytest.mark.asyncio
async def test_only_owners_and_admins_transfer_and_never_across_fellowships(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader, member)
    other_fellowship = world.add_fellowship("Southside")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    outsider = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=other_fellowship)
    other_leader = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=other_fellowship)
    foreign_group = (await world.create_group(other_owner, "Foreign", other_leader, fellowship_id=other_fellowship))["id"]

    await expect_error(world.move(leader, member, None), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.move(member, member, None), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.move(world.owner, member, foreign_group), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    await expect_error(world.move(world.owner, outsider, group_id), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    await expect_error(world.move(other_owner, member, None, fellowship_id=world.fellowship_id), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.membership_of(member).group_id == UUID(group_id)


# --- Archive and reorganization -----------------------------------------------------------


@pytest.mark.asyncio
async def test_reorganization_creates_new_groups_then_archives_the_old_one_without_reusing_it(monkeypatch) -> None:
    world = World(monkeypatch)
    old_leader, staying, moving = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    old_group = await world.grouped(old_leader, staying, moving, name="Young adults")
    new_leader = world.member_with_role(FellowshipRole.MEMBER)
    new_group = await world.grouped(new_leader, name="Young adults")
    await world.move(world.owner, moving, new_group)

    archived = await world.archive_group(world.owner, old_group)

    assert (archived["id"], archived["status"], archived["memberCount"], archived["members"]) == (old_group, "archived", 0, [])
    assert archived["awaitingGroupLeader"] is False
    assert new_group != old_group
    for released in (old_leader, staying):
        assert (world.membership_of(released).role, world.membership_of(released).group_id) == (FellowshipRole.MEMBER, None)
    assert world.membership_of(moving).group_id == UUID(new_group)
    assert [item["id"] for item in (await world.groups_list(world.owner))["items"]] == [new_group]
    assert [item["id"] for item in (await world.groups_list(world.owner, status="archived"))["items"]] == [old_group]


@pytest.mark.asyncio
async def test_archived_group_rejects_new_members_and_archiving_again_changes_nothing(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, newcomer = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader)
    first = await world.archive_group(world.owner, group_id)

    again = await world.archive_group(world.owner, group_id)

    assert again == first
    await expect_error(world.assign(world.owner, group_id, newcomer), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.move(world.owner, newcomer, group_id), 409, FellowshipErrorCode.GROUP_ARCHIVED)


@pytest.mark.asyncio
async def test_archived_owner_or_admin_keeps_their_role_after_release(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    group_id = await world.grouped(admin)

    await world.archive_group(world.owner, group_id)

    assert (world.membership_of(admin).role, world.membership_of(admin).group_id) == (FellowshipRole.ADMIN, None)


@pytest.mark.asyncio
async def test_only_owners_and_admins_archive_groups_of_their_own_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader, member)
    other_fellowship = world.add_fellowship("Southside")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)

    await expect_error(world.archive_group(leader, group_id), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.archive_group(member, group_id), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.archive_group(other_owner, group_id, fellowship_id=other_fellowship), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    assert (await world.group(world.owner, group_id))["status"] == "active"


# --- Dissolution --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_dissolves_the_fellowship_and_every_membership_ends(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    admin, member = world.member_with_role(FellowshipRole.ADMIN), world.member_with_role(FellowshipRole.MEMBER)
    world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    elsewhere = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=other_fellowship)
    world.primary.primary_by_user[member.id] = world.fellowship_id
    world.primary.primary_by_user[elsewhere.id] = other_fellowship
    token = await world.invite(world.owner, policy="approval")
    applicant = world.end_users.add()
    application = (await world.join(applicant, token))["application"]

    await world.dissolve(world.owner)

    assert {user_id for fellowship_id, user_id, _ in world.fellowships.ended if fellowship_id == world.fellowship_id} == {world.owner.id, admin.id, member.id}
    assert world.primary.primary_by_user == {member.id: None, elsewhere.id: other_fellowship}
    assert world.admission.applications[UUID(application["id"])].status == ApplicationStatus.CANCELLED
    await expect_error(world.members(admin), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.resolve(applicant, token), 404, FellowshipErrorCode.INVITATION_NOT_FOUND)
    await expect_error(world.dissolve(world.owner), 404, FellowshipErrorCode.NOT_FOUND)
    assert world.in_fellowship(elsewhere, other_fellowship)


@pytest.mark.asyncio
async def test_only_the_owner_dissolves(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader)
    other_fellowship = world.add_fellowship("Southside")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)

    await expect_error(world.dissolve(admin), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.dissolve(leader), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.dissolve(other_owner), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.fellowship_id in world.fellowships.fellowships


# --- Directory visibility after lifecycle changes (ROO-190) ---------------------------------


@pytest.mark.asyncio
async def test_a_transfer_moves_the_directory_to_the_new_group_on_the_next_request(monkeypatch) -> None:
    world = World(monkeypatch)
    old_leader, mover, new_leader = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    old_group = await world.grouped(old_leader, mover, name="Young adults")
    new_group = await world.grouped(new_leader, name="Couples")
    assert (await world.group(mover, old_group))["id"] == old_group

    await world.move(world.owner, mover, new_group)

    await expect_error(world.group(mover, old_group), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.group(mover, new_group))["memberCount"] == 2
    assert [item["id"] for item in (await world.groups_list(mover, status="all"))["items"]] == [new_group]
    assert {item["userId"] for item in (await world.members(mover))["items"]} == {str(mover.id), str(new_leader.id)}
    assert (await world.members(mover, group_id=old_group))["items"] == []

    await world.move(world.owner, mover, None)

    assert (await world.members(mover))["visibleScope"] == "none"
    assert (await world.groups_list(mover))["items"] == []
    await expect_error(world.group(mover, new_group), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_archiving_a_group_leaves_its_former_members_unassigned_in_the_directory(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(2))
    group_id = await world.grouped(leader, member)

    await world.archive_group(world.owner, group_id)

    for released in (leader, member):
        assert (await world.members(released))["visibleScope"] == "none"
        assert (await world.groups_list(released, status="archived"))["items"] == []
        await expect_error(world.group(released, group_id), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.group(world.owner, group_id))["status"] == "archived"


@pytest.mark.asyncio
async def test_a_departed_member_reads_no_directory_even_with_a_cached_group_id(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(2))
    group_id = await world.grouped(leader, member)

    await world.leave(member)

    await expect_error(world.group(member, group_id), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.members(member, group_id=group_id), 403, FellowshipErrorCode.NOT_MEMBER)


@pytest.mark.asyncio
async def test_a_removed_member_reads_no_directory_on_the_next_request(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(2))
    group_id = await world.grouped(leader, member)
    assert (await world.members(member))["visibleScope"] == "group"

    await world.remove(world.owner, member)

    await expect_error(world.members(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.groups_list(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.group(member, group_id), 403, FellowshipErrorCode.NOT_MEMBER)
