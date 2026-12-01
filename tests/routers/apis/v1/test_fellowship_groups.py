"""HTTP seam for Group administration, roles, and ownership handover, with the real Group service."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipDiscoverability, FellowshipErrorCode, FellowshipRole
from portal.domain.fellowship.entities import Fellowship, FellowshipGroup, FellowshipMember, FellowshipMembership
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_groups as groups_router_module
from portal.routers.apis.v1.fellowship_groups import (
    assign_group_member,
    change_member_role,
    create_group,
    get_group,
    list_groups,
    list_members,
    transfer_ownership,
)
from portal.serializers.apis.v1.fellowship_groups import AssignGroupMemberRequest, ChangeMemberRoleRequest, CreateGroupRequest, TransferOwnershipRequest
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings, StubFellowshipRepository
from tests.routers.apis.v1.test_fellowship_admission import StubEndUsers

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


class StubGroupRepository:
    """In-memory Groups over the same memberships the Fellowship stub holds."""

    def __init__(self, fellowships: StubFellowshipRepository):
        self.fellowships = fellowships
        self.groups: dict[UUID, FellowshipGroup] = {}
        self.display_names: dict[UUID, str] = {}

    async def insert_group(self, payload: dict) -> None:
        group = FellowshipGroup.model_validate(payload)
        self.groups[group.id] = group

    async def get_group(self, *, fellowship_id: UUID, group_id: UUID):
        group = self.groups.get(group_id)
        return group if group is not None and group.fellowship_id == fellowship_id else None

    async def list_groups(self, fellowship_id: UUID):
        return sorted((group for group in self.groups.values() if group.fellowship_id == fellowship_id), key=lambda group: group.created_at)

    def _member(self, membership: FellowshipMembership) -> FellowshipMember:
        return FellowshipMember(
            membership_id=membership.id,
            fellowship_id=membership.fellowship_id,
            user_id=membership.user_id,
            display_name=self.display_names.get(membership.user_id),
            role=membership.role,
            group_id=membership.group_id,
            joined_at=START,
        )

    async def list_members(self, fellowship_id: UUID):
        return [self._member(item) for item in self.fellowships.memberships.values() if item.fellowship_id == fellowship_id]

    async def get_member(self, *, fellowship_id: UUID, user_id: UUID):
        membership = self.fellowships.memberships.get((fellowship_id, user_id))
        return None if membership is None else self._member(membership)

    async def count_group_members(self, group_id: UUID) -> int:
        return sum(1 for item in self.fellowships.memberships.values() if item.group_id == group_id)

    async def count_group_leaders(self, group_id: UUID) -> int:
        return sum(1 for item in self.fellowships.memberships.values() if item.group_id == group_id and self._member(item).is_group_leader)

    async def update_member(self, *, membership_id: UUID, role: FellowshipRole, group_id) -> None:
        for key, item in self.fellowships.memberships.items():
            if item.id == membership_id:
                self.fellowships.memberships[key] = item.model_copy(update={"role": role, "group_id": group_id})
                return


class LockingFellowships(StubFellowshipRepository):
    def __init__(self):
        super().__init__()
        self.locks: list[UUID] = []

    async def lock_fellowship(self, fellowship_id: UUID) -> bool:
        self.locks.append(fellowship_id)
        return fellowship_id in self.fellowships


class World:
    """One Fellowship with an Owner; act as any End user through the HTTP handlers."""

    def __init__(self, monkeypatch, *, max_group_members: int = 15):
        self.monkeypatch = monkeypatch
        self.end_users = StubEndUsers()
        self.fellowships = LockingFellowships()
        self.groups = StubGroupRepository(self.fellowships)
        self.capacity = StubCapacitySettings(max_group_members=max_group_members)
        self.service = FellowshipGroupService(
            end_user_repository=self.end_users,
            fellowship_repository=self.fellowships,
            group_repository=self.groups,
            capacity_settings=self.capacity,
            clock=lambda: START,
        )
        self.fellowship_id = self.add_fellowship("Northside")
        self.owner = self.member_with_role(FellowshipRole.OWNER, name="Olive")

    def add_fellowship(self, name: str) -> UUID:
        fellowship_id = uuid4()
        self.fellowships.fellowships[fellowship_id] = Fellowship(id=fellowship_id, name=name, discoverability=FellowshipDiscoverability.PRIVATE)
        return fellowship_id

    def member_with_role(self, role: FellowshipRole, *, name: str | None = None, fellowship_id: UUID | None = None) -> EndUser:
        end_user = self.end_users.add()
        target = fellowship_id or self.fellowship_id
        self.fellowships.memberships[(target, end_user.id)] = FellowshipMembership(
            id=uuid4(), fellowship_id=target, user_id=end_user.id, role=role, covenant_accepted_at=START
        )
        if name is not None:
            self.groups.display_names[end_user.id] = name
        return end_user

    def membership_of(self, end_user: EndUser, fellowship_id: UUID | None = None) -> FellowshipMembership:
        return self.fellowships.memberships[(fellowship_id or self.fellowship_id, end_user.id)]

    def act_as(self, end_user: EndUser) -> None:
        self.monkeypatch.setattr(groups_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    async def create_group(self, actor: EndUser, name: str, leader: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await create_group(
            fellowship_id=fellowship_id or self.fellowship_id, request=CreateGroupRequest(name=name, leader_user_id=leader.id), group_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def assign(self, actor: EndUser, group_id: str, member: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await assign_group_member(
            fellowship_id=fellowship_id or self.fellowship_id,
            group_id=UUID(group_id),
            request=AssignGroupMemberRequest(user_id=member.id),
            group_service=self.service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def change_role(self, actor: EndUser, target: EndUser, role: str):
        self.act_as(actor)
        response = await change_member_role(
            fellowship_id=self.fellowship_id, user_id=target.id, request=ChangeMemberRoleRequest(role=role), group_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def transfer(self, actor: EndUser, new_owner: EndUser):
        self.act_as(actor)
        response = await transfer_ownership(
            fellowship_id=self.fellowship_id, request=TransferOwnershipRequest(new_owner_user_id=new_owner.id), group_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def members(self, actor: EndUser, *, name=None, role=None, group_id=None, unassigned=None, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await list_members(
            fellowship_id=fellowship_id or self.fellowship_id,
            name=name,
            role=role,
            group_id=None if group_id is None else UUID(group_id),
            unassigned=unassigned,
            group_service=self.service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def groups_list(self, actor: EndUser, *, name=None, status="active"):
        self.act_as(actor)
        response = await list_groups(fellowship_id=self.fellowship_id, name=name, status=status, group_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def group(self, actor: EndUser, group_id: str):
        self.act_as(actor)
        response = await get_group(fellowship_id=self.fellowship_id, group_id=UUID(group_id), group_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    def archive(self, group_id: str) -> None:
        group = self.groups.groups[UUID(group_id)]
        self.groups.groups[group.id] = group.model_copy(update={"archived_at": START})


async def expect_error(awaitable, status_code: int, error_code: FellowshipErrorCode) -> None:
    with pytest.raises(ApiBaseException) as raised:
        await awaitable
    assert (raised.value.status_code, raised.value.error_code) == (status_code, error_code.value)


# --- Group creation -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_creates_group_and_an_unassigned_member_becomes_its_group_leader(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")

    payload = await world.create_group(world.owner, "  Young adults ", leader)

    assert payload["name"] == "Young adults"
    assert payload["fellowshipId"] == str(world.fellowship_id)
    assert payload["status"] == "active"
    assert payload["memberCount"] == 1
    assert payload["maxMembers"] == 15
    assert payload["awaitingGroupLeader"] is False
    assert payload["leaders"] == [{"userId": str(leader.id), "displayName": "Lydia"}]
    assert payload["members"] == [
        {
            "userId": str(leader.id),
            "displayName": "Lydia",
            "role": "group_leader",
            "groupId": payload["id"],
            "groupName": "Young adults",
            "isGroupLeader": True,
            "joinedAt": "2026-11-28T12:00:00Z",
        }
    ]
    assert world.membership_of(leader).role == FellowshipRole.GROUP_LEADER
    assert world.fellowships.locks == [world.fellowship_id]


@pytest.mark.asyncio
async def test_owner_leading_a_group_keeps_the_owner_role_and_also_leads_it(monkeypatch) -> None:
    world = World(monkeypatch)

    payload = await world.create_group(world.owner, "Hosts", world.owner)

    assert payload["members"][0]["role"] == "owner"
    assert payload["members"][0]["isGroupLeader"] is True
    assert world.membership_of(world.owner).role == FellowshipRole.OWNER


@pytest.mark.asyncio
async def test_admin_creates_groups_but_group_leaders_and_members_cannot(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)
    other = world.member_with_role(FellowshipRole.MEMBER)
    group = await world.create_group(admin, "A", member)

    await expect_error(world.create_group(member, "B", other), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert world.membership_of(member).role == FellowshipRole.GROUP_LEADER
    assert len(world.groups.groups) == 1
    assert group["leaders"][0]["userId"] == str(member.id)


@pytest.mark.asyncio
async def test_create_group_refuses_a_leader_who_is_grouped_or_not_in_the_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    await world.create_group(world.owner, "A", leader)
    stranger = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=world.add_fellowship("Elsewhere"))

    await expect_error(world.create_group(world.owner, "B", leader), 409, FellowshipErrorCode.MEMBER_ALREADY_GROUPED)
    await expect_error(world.create_group(world.owner, "C", stranger), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    assert len(world.groups.groups) == 1


@pytest.mark.asyncio
async def test_non_member_cannot_create_a_group(monkeypatch) -> None:
    world = World(monkeypatch)
    outsider_fellowship = world.add_fellowship("Elsewhere")
    outsider = world.member_with_role(FellowshipRole.OWNER, fellowship_id=outsider_fellowship)
    leader = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.create_group(outsider, "A", leader), 403, FellowshipErrorCode.NOT_MEMBER)


# --- Assignment ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_manager_assigns_an_unassigned_member_who_keeps_the_member_role(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    group = await world.create_group(world.owner, "A", leader)

    payload = await world.assign(world.owner, group["id"], member)

    assert payload == {
        "userId": str(member.id),
        "displayName": "Mark",
        "role": "member",
        "groupId": group["id"],
        "groupName": "A",
        "isGroupLeader": False,
        "joinedAt": "2026-11-28T12:00:00Z",
    }
    assert (await world.group(world.owner, group["id"]))["memberCount"] == 2


@pytest.mark.asyncio
async def test_assignment_refuses_the_place_after_group_capacity(monkeypatch) -> None:
    world = World(monkeypatch, max_group_members=2)
    leader, first, second = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    group = await world.create_group(world.owner, "A", leader)
    await world.assign(world.owner, group["id"], first)

    await expect_error(world.assign(world.owner, group["id"], second), 409, FellowshipErrorCode.GROUP_FULL)
    assert world.membership_of(second).group_id is None


@pytest.mark.asyncio
async def test_a_member_belongs_to_at_most_one_group(monkeypatch) -> None:
    world = World(monkeypatch)
    leader_a, leader_b, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    group_a = await world.create_group(world.owner, "A", leader_a)
    group_b = await world.create_group(world.owner, "B", leader_b)
    await world.assign(world.owner, group_a["id"], member)

    again = await world.assign(world.owner, group_a["id"], member)
    await expect_error(world.assign(world.owner, group_b["id"], member), 409, FellowshipErrorCode.MEMBER_ALREADY_GROUPED)

    assert again["groupId"] == group_a["id"]
    assert str(world.membership_of(member).group_id) == group_a["id"]


@pytest.mark.asyncio
async def test_assignment_refuses_groups_of_another_fellowship_and_archived_groups(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Elsewhere")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    foreign_group = await world.create_group(other_owner, "Foreign", other_owner, fellowship_id=other_fellowship)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group = await world.create_group(world.owner, "A", leader)
    world.archive(group["id"])

    await expect_error(world.assign(world.owner, foreign_group["id"], member), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    await expect_error(world.assign(world.owner, group["id"], member), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.assign(other_owner, foreign_group["id"], member, fellowship_id=other_fellowship), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)


@pytest.mark.asyncio
async def test_group_leaders_and_members_cannot_assign(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group = await world.create_group(world.owner, "A", leader)

    await expect_error(world.assign(leader, group["id"], member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.assign(member, group["id"], member), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_admin_group_participation_is_optional_and_carries_group_leader_responsibility(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN, name="Ada")
    leader = world.member_with_role(FellowshipRole.MEMBER)
    group = await world.create_group(world.owner, "A", leader)

    # An unassigned Admin still sees every Group and Member.
    assert (await world.group(admin, group["id"]))["memberCount"] == 1
    assert len((await world.members(admin))["items"]) == 3

    payload = await world.assign(admin, group["id"], admin)

    assert (payload["role"], payload["isGroupLeader"]) == ("admin", True)
    leaders = (await world.group(world.owner, group["id"]))["leaders"]
    assert {item["userId"] for item in leaders} == {str(leader.id), str(admin.id)}


# --- Lists and detail ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_list_filters_by_name_role_group_and_unassigned(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN, name="Ada")
    leader = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")
    grouped = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    loose = world.member_with_role(FellowshipRole.MEMBER, name="Marta")
    group = await world.create_group(world.owner, "A", leader)
    await world.assign(world.owner, group["id"], grouped)
    await world.assign(world.owner, group["id"], admin)

    def names(payload):
        return sorted(item["displayName"] for item in payload["items"])

    owner = world.owner
    assert (await world.members(owner))["visibleScope"] == "fellowship"
    assert names(await world.members(owner)) == ["Ada", "Lydia", "Mark", "Marta", "Olive"]
    assert names(await world.members(owner, name="mar")) == ["Mark", "Marta"]
    assert names(await world.members(owner, role="member")) == ["Mark", "Marta"]
    assert names(await world.members(owner, role="group_leader")) == ["Ada", "Lydia"]
    assert names(await world.members(owner, role="admin")) == ["Ada"]
    assert names(await world.members(owner, group_id=group["id"])) == ["Ada", "Lydia", "Mark"]
    assert names(await world.members(owner, unassigned=True)) == ["Marta", "Olive"]
    assert names(await world.members(owner, unassigned=False)) == ["Ada", "Lydia", "Mark"]
    assert names(await world.members(owner, name="mar", unassigned=True)) == ["Marta"]
    await expect_error(world.members(owner, role="owner_admin"), 400, FellowshipErrorCode.INVALID_ROLE)
    await expect_error(world.members(loose, role="owner_admin"), 400, FellowshipErrorCode.INVALID_ROLE)


@pytest.mark.asyncio
async def test_lists_are_closed_to_people_outside_the_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Elsewhere")
    outsider = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)

    await expect_error(world.members(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.groups_list(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    # Filtering by a Group id from another Fellowship reveals nothing.
    foreign = await world.create_group(outsider, "Foreign", outsider, fellowship_id=other_fellowship)
    assert (await world.members(world.owner, group_id=foreign["id"]))["items"] == []
    await expect_error(world.group(world.owner, foreign["id"]), 404, FellowshipErrorCode.GROUP_NOT_FOUND)


@pytest.mark.asyncio
async def test_group_list_filters_by_name_and_operating_or_archived_status(monkeypatch) -> None:
    world = World(monkeypatch)
    leaders = [world.member_with_role(FellowshipRole.MEMBER) for _ in range(3)]
    youth = await world.create_group(world.owner, "Youth", leaders[0])
    await world.create_group(world.owner, "Young couples", leaders[1])
    old = await world.create_group(world.owner, "Old youth", leaders[2])
    world.archive(old["id"])
    admin = world.member_with_role(FellowshipRole.ADMIN)

    def names(payload):
        return [item["name"] for item in payload["items"]]

    assert (await world.groups_list(admin))["visibleScope"] == "fellowship"
    assert names(await world.groups_list(admin)) == ["Youth", "Young couples"]
    assert names(await world.groups_list(admin, status="archived")) == ["Old youth"]
    assert names(await world.groups_list(admin, status="all", name="YOUTH")) == ["Youth", "Old youth"]
    assert (await world.groups_list(admin, status="archived"))["items"][0]["status"] == "archived"
    assert "members" not in (await world.groups_list(admin))["items"][0]
    assert youth["memberCount"] == 1
    assert (await world.group(admin, old["id"]))["status"] == "archived"
    await expect_error(world.groups_list(admin, status="closed"), 400, FellowshipErrorCode.INVALID_GROUP_STATUS)


# --- Roles --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_only_the_owner_appoints_and_removes_admins(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.change_role(admin, member, "admin"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    appointed = await world.change_role(world.owner, member, "admin")
    await expect_error(world.change_role(admin, member, "member"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    removed = await world.change_role(world.owner, member, "member")

    assert (appointed["role"], removed["role"]) == ("admin", "member")


@pytest.mark.asyncio
async def test_managers_appoint_and_remove_group_leaders_within_a_group(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    leader, member, loose = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    group = await world.create_group(world.owner, "A", leader)
    await world.assign(world.owner, group["id"], member)

    appointed = await world.change_role(admin, member, "group_leader")
    await expect_error(world.change_role(admin, loose, "group_leader"), 409, FellowshipErrorCode.GROUP_REQUIRED)
    removed = await world.change_role(admin, leader, "member")

    assert (appointed["role"], appointed["isGroupLeader"]) == ("group_leader", True)
    assert (removed["role"], removed["isGroupLeader"], removed["groupId"]) == ("member", False, group["id"])


@pytest.mark.asyncio
async def test_removing_the_last_group_leader_is_refused(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    group = await world.create_group(world.owner, "A", leader)
    admin_group = await world.create_group(world.owner, "B", admin)

    await expect_error(world.change_role(world.owner, leader, "member"), 409, FellowshipErrorCode.LAST_GROUP_LEADER)
    # Demoting an Admin who alone leads a Group must keep someone responsible for it.
    await expect_error(world.change_role(world.owner, admin, "member"), 409, FellowshipErrorCode.LAST_GROUP_LEADER)
    handed = await world.change_role(world.owner, admin, "group_leader")

    assert world.membership_of(leader).role == FellowshipRole.GROUP_LEADER
    assert (handed["role"], handed["groupId"], handed["isGroupLeader"]) == ("group_leader", admin_group["id"], True)
    assert (await world.group(world.owner, group["id"]))["leaders"][0]["userId"] == str(leader.id)


@pytest.mark.asyncio
async def test_the_last_leader_of_an_archived_group_may_step_down(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    group = await world.create_group(world.owner, "Old", leader)
    world.archive(group["id"])

    payload = await world.change_role(world.owner, leader, "member")

    assert (payload["role"], payload["groupId"]) == ("member", group["id"])


@pytest.mark.asyncio
async def test_a_non_member_sending_an_unknown_role_is_refused_as_outsider(monkeypatch) -> None:
    world = World(monkeypatch)
    outsider = world.member_with_role(FellowshipRole.OWNER, fellowship_id=world.add_fellowship("Elsewhere"))
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.change_role(outsider, member, "boss"), 403, FellowshipErrorCode.NOT_MEMBER)


@pytest.mark.asyncio
async def test_role_changes_refuse_self_grants_the_owner_and_unknown_roles(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.change_role(member, member, "admin"), 403, FellowshipErrorCode.SELF_ROLE_CHANGE)
    await expect_error(world.change_role(admin, admin, "member"), 403, FellowshipErrorCode.SELF_ROLE_CHANGE)
    await expect_error(world.change_role(world.owner, world.owner, "admin"), 403, FellowshipErrorCode.SELF_ROLE_CHANGE)
    await expect_error(world.change_role(admin, world.owner, "member"), 409, FellowshipErrorCode.SOLE_OWNER)
    await expect_error(world.change_role(world.owner, member, "owner"), 400, FellowshipErrorCode.INVALID_ROLE)
    await expect_error(world.change_role(member, admin, "member"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (world.membership_of(member).role, world.membership_of(admin).role) == (FellowshipRole.MEMBER, FellowshipRole.ADMIN)


@pytest.mark.asyncio
async def test_role_change_target_must_belong_to_the_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    stranger = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=world.add_fellowship("Elsewhere"))

    await expect_error(world.change_role(world.owner, stranger, "admin"), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)


# --- Ownership ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_transfers_ownership_and_becomes_an_admin(monkeypatch) -> None:
    world = World(monkeypatch)
    successor = world.member_with_role(FellowshipRole.MEMBER, name="Sam")

    payload = await world.transfer(world.owner, successor)

    assert (payload["previousOwner"]["userId"], payload["previousOwner"]["role"]) == (str(world.owner.id), "admin")
    assert (payload["owner"]["userId"], payload["owner"]["role"], payload["owner"]["displayName"]) == (str(successor.id), "owner", "Sam")
    owners = [item for item in world.fellowships.memberships.values() if item.role == FellowshipRole.OWNER]
    assert [item.user_id for item in owners] == [successor.id]
    await expect_error(world.transfer(world.owner, successor), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_transferring_ownership_keeps_both_peoples_group_leadership(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    owner_group = await world.create_group(world.owner, "A", world.owner)
    leader_group = await world.create_group(world.owner, "B", leader)

    payload = await world.transfer(world.owner, leader)

    assert (payload["previousOwner"]["groupId"], payload["previousOwner"]["isGroupLeader"]) == (owner_group["id"], True)
    assert (payload["owner"]["groupId"], payload["owner"]["isGroupLeader"]) == (leader_group["id"], True)


@pytest.mark.asyncio
async def test_only_the_owner_transfers_ownership_to_another_member(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    stranger = world.member_with_role(FellowshipRole.MEMBER, fellowship_id=world.add_fellowship("Elsewhere"))

    await expect_error(world.transfer(admin, admin), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.transfer(world.owner, world.owner), 403, FellowshipErrorCode.SELF_ROLE_CHANGE)
    await expect_error(world.transfer(world.owner, stranger), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    assert world.membership_of(world.owner).role == FellowshipRole.OWNER


# --- Directory visibility (ROO-190) -------------------------------------------------------


class Directory:
    """Northside as in the ROO-189 cast: Olive (Owner) and Tim (Admin) outside Groups, Ada (Admin) in Young adults,
    Lydia leads Young adults with Mark, Paul leads Couples with Anna, Grace is Unassigned."""

    def __init__(self, world: World):
        self.world = world
        self.owner = world.owner
        self.tim = world.member_with_role(FellowshipRole.ADMIN, name="Tim")
        self.ada = world.member_with_role(FellowshipRole.ADMIN, name="Ada")
        self.lydia = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")
        self.mark = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
        self.paul = world.member_with_role(FellowshipRole.MEMBER, name="Paul")
        self.anna = world.member_with_role(FellowshipRole.MEMBER, name="Anna")
        self.grace = world.member_with_role(FellowshipRole.MEMBER, name="Grace")

    async def build(self) -> "Directory":
        self.young_adults = (await self.world.create_group(self.owner, "Young adults", self.lydia))["id"]
        self.couples = (await self.world.create_group(self.owner, "Couples", self.paul))["id"]
        for member in (self.mark, self.ada):
            await self.world.assign(self.owner, self.young_adults, member)
        await self.world.assign(self.owner, self.couples, self.anna)
        return self


def member_names(payload) -> list[str]:
    return sorted(item["displayName"] for item in payload["items"])


def group_names(payload) -> list[str]:
    return [item["name"] for item in payload["items"]]


@pytest.mark.asyncio
async def test_owners_and_admins_read_the_whole_directory_with_or_without_a_group(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()
    everyone = ["Ada", "Anna", "Grace", "Lydia", "Mark", "Olive", "Paul", "Tim"]

    for manager in (cast.owner, cast.tim, cast.ada):
        members = await world.members(manager)
        assert (members["visibleScope"], member_names(members)) == ("fellowship", everyone)
        groups = await world.groups_list(manager)
        assert (groups["visibleScope"], group_names(groups)) == ("fellowship", ["Young adults", "Couples"])
        assert member_names(await world.members(manager, group_id=cast.couples)) == ["Anna", "Paul"]
        assert [item["displayName"] for item in (await world.group(manager, cast.couples))["members"]] == ["Paul", "Anna"]


@pytest.mark.asyncio
async def test_group_leaders_and_members_read_only_their_own_group(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()

    for reader in (cast.lydia, cast.mark):
        members = await world.members(reader)
        # The Admin in the Group is listed; the Owner, other Groups, and Unassigned members are not.
        assert (members["visibleScope"], member_names(members)) == ("group", ["Ada", "Lydia", "Mark"])
        groups = await world.groups_list(reader)
        assert (groups["visibleScope"], group_names(groups)) == ("group", ["Young adults"])
        detail = await world.group(reader, cast.young_adults)
        assert (detail["memberCount"], sorted(item["displayName"] for item in detail["members"])) == (3, ["Ada", "Lydia", "Mark"])
        await expect_error(world.group(reader, cast.couples), 403, FellowshipErrorCode.PERMISSION_DENIED)

    assert member_names(await world.members(cast.anna)) == ["Anna", "Paul"]
    await expect_error(world.group(cast.paul, cast.young_adults), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_unassigned_members_read_no_directory_entries(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()

    members = await world.members(cast.grace)
    assert (members["visibleScope"], members["items"]) == ("none", [])
    groups = await world.groups_list(cast.grace, status="all")
    assert (groups["visibleScope"], groups["items"]) == ("none", [])
    for filters in ({"unassigned": True}, {"group_id": cast.young_adults}, {"name": "grace"}, {"role": "member"}):
        assert (await world.members(cast.grace, **filters))["items"] == [], filters
    for group_id in (cast.young_adults, cast.couples):
        await expect_error(world.group(cast.grace, group_id), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_filters_only_narrow_a_group_scoped_directory(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()
    mark = cast.mark

    assert (await world.members(mark, group_id=cast.couples))["items"] == []
    assert (await world.members(mark, unassigned=True))["items"] == []
    assert member_names(await world.members(mark, unassigned=False)) == ["Ada", "Lydia", "Mark"]
    assert member_names(await world.members(mark, group_id=cast.young_adults)) == ["Ada", "Lydia", "Mark"]
    assert member_names(await world.members(mark, name="a")) == ["Ada", "Lydia", "Mark"]
    assert member_names(await world.members(mark, name="ann")) == []
    assert member_names(await world.members(mark, role="owner")) == []
    assert member_names(await world.members(mark, role="admin")) == ["Ada"]
    assert member_names(await world.members(mark, role="group_leader")) == ["Ada", "Lydia"]
    assert member_names(await world.members(mark, role="member", name="mar")) == ["Mark"]
    assert (await world.groups_list(mark, status="archived"))["items"] == []
    assert group_names(await world.groups_list(mark, status="all")) == ["Young adults"]
    assert (await world.groups_list(mark, name="couples"))["items"] == []
    await expect_error(world.members(mark, role="owner_admin"), 400, FellowshipErrorCode.INVALID_ROLE)
    await expect_error(world.groups_list(mark, status="closed"), 400, FellowshipErrorCode.INVALID_GROUP_STATUS)


@pytest.mark.asyncio
async def test_guessed_group_ids_answer_not_found_before_any_visibility_check(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()
    other_fellowship = world.add_fellowship("Elsewhere")
    outsider = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    foreign = (await world.create_group(outsider, "Foreign", outsider, fellowship_id=other_fellowship))["id"]

    for reader in (cast.mark, cast.grace):
        await expect_error(world.group(reader, foreign), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
        await expect_error(world.group(reader, str(uuid4())), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
        assert (await world.members(reader, group_id=foreign))["items"] == []


@pytest.mark.asyncio
async def test_role_changes_apply_to_the_next_directory_read(monkeypatch) -> None:
    world = World(monkeypatch)
    cast = await Directory(world).build()

    await world.change_role(cast.owner, cast.mark, "admin")
    assert (await world.members(cast.mark))["visibleScope"] == "fellowship"
    assert (await world.group(cast.mark, cast.couples))["name"] == "Couples"

    await world.change_role(cast.owner, cast.ada, "member")
    assert member_names(await world.members(cast.ada)) == ["Ada", "Lydia", "Mark"]
    await expect_error(world.group(cast.ada, cast.couples), 403, FellowshipErrorCode.PERMISSION_DENIED)

    await world.change_role(cast.owner, cast.tim, "member")
    assert (await world.members(cast.tim))["visibleScope"] == "none"
    await expect_error(world.group(cast.tim, cast.young_adults), 403, FellowshipErrorCode.PERMISSION_DENIED)
