"""HTTP seam for Fellowship homepage membership and capacity metadata (ROO-195)."""

import json
from uuid import UUID

import pytest

from portal.domain.fellowship.constants import FellowshipErrorCode, FellowshipRole
from portal.exceptions.responses import ForbiddenException
from portal.routers.apis.v1.fellowship import (
    accept_fellowship_covenant,
    create_fellowship,
    get_fellowship,
    list_fellowships,
    set_primary_fellowship,
    update_fellowship_settings,
)
from portal.serializers.apis.v1.fellowship import CreateFellowshipRequest, SetPrimaryFellowshipRequest, UpdateFellowshipSettingsRequest
from tests.routers.apis.v1.test_fellowship_lifecycle import World


async def _get(world: World, actor, fellowship_id: UUID | None = None) -> dict:
    world.act_as(actor)
    response = await get_fellowship(fellowship_id=fellowship_id or world.fellowship_id, fellowship_service=world.fellowship_service)
    return response.model_dump(mode="json", by_alias=True)


async def _list(world: World, actor) -> dict:
    world.act_as(actor)
    response = await list_fellowships(fellowship_service=world.fellowship_service)
    return response.model_dump(mode="json", by_alias=True)


@pytest.mark.asyncio
async def test_role_variants_and_managers_count_normally_when_assigned(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN, name="Tim")
    leader = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    other_leader = world.member_with_role(FellowshipRole.MEMBER, name="Paul")
    unassigned = world.member_with_role(FellowshipRole.MEMBER, name="Grace")

    young_adults = await world.create_group(world.owner, "Young adults", leader)
    couples = await world.create_group(world.owner, "Couples", other_leader)
    archived_leader = world.member_with_role(FellowshipRole.MEMBER, name="Former")
    archived = await world.create_group(world.owner, "Students 2025", archived_leader)
    await world.archive_group(world.owner, archived["id"])
    await world.remove(world.owner, archived_leader)
    await world.assign(world.owner, young_adults["id"], member)
    # Assign Admin into Couples: managers count normally and carry Group Leader responsibility.
    await world.assign(world.owner, couples["id"], admin)

    # 6 active members: owner, admin, leader, member, other_leader, unassigned. 2 operating Groups.
    expected_capacity = {"maxActiveMembers": 50, "maxGroupMembers": 15}

    owner_view = await _get(world, world.owner)
    assert owner_view["role"] == "owner"
    assert owner_view["activeMemberCount"] == 6
    assert owner_view["operatingGroupCount"] == 2
    assert owner_view["capacity"] == expected_capacity
    assert owner_view["myGroup"] is None

    admin_view = await _get(world, admin)
    assert admin_view["role"] == "admin"
    assert admin_view["activeMemberCount"] == 6
    assert admin_view["operatingGroupCount"] == 2
    assert admin_view["myGroup"] == {"id": couples["id"], "name": "Couples", "memberCount": 2, "isGroupLeader": True}

    leader_view = await _get(world, leader)
    assert leader_view["role"] == "group_leader"
    assert leader_view["myGroup"] == {"id": young_adults["id"], "name": "Young adults", "memberCount": 2, "isGroupLeader": True}

    member_view = await _get(world, member)
    assert member_view["role"] == "member"
    assert member_view["activeMemberCount"] == 6
    assert member_view["operatingGroupCount"] == 2
    assert member_view["capacity"] == expected_capacity
    assert member_view["myGroup"] == {"id": young_adults["id"], "name": "Young adults", "memberCount": 2, "isGroupLeader": False}

    unassigned_view = await _get(world, unassigned)
    assert unassigned_view["role"] == "member"
    assert unassigned_view["activeMemberCount"] == 6
    assert unassigned_view["operatingGroupCount"] == 2
    assert unassigned_view["capacity"] == expected_capacity
    assert unassigned_view["myGroup"] is None

    # No member identities or other Group ids/names leak into the aggregate response.
    raw = json.dumps(unassigned_view)
    for person in (world.owner, admin, leader, member, other_leader):
        assert str(person.id) not in raw
    for label in ("Tim", "Lydia", "Mark", "Paul", "Grace", "Young adults", "Couples", "Students 2025", young_adults["id"], couples["id"]):
        assert label not in raw


@pytest.mark.asyncio
async def test_no_groups_is_valid_state_with_capacity_metadata(monkeypatch) -> None:
    world = World(monkeypatch)

    world.act_as(world.owner)
    created = (
        await create_fellowship(
            request=CreateFellowshipRequest(name="Hillside", description=None, discoverability="private", covenant_accepted=True),
            fellowship_service=world.fellowship_service,
        )
    ).model_dump(mode="json", by_alias=True)

    assert created["activeMemberCount"] == 1
    assert created["operatingGroupCount"] == 0
    assert created["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}
    assert created["myGroup"] is None

    fetched = await _get(world, world.owner, UUID(created["id"]))
    assert fetched["activeMemberCount"] == 1
    assert fetched["operatingGroupCount"] == 0
    assert fetched["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}
    assert fetched["myGroup"] is None

    # Archiving the only Group returns to operatingGroupCount == 0 while keeping capacity.
    solo = await world.create_group(world.owner, "Only group", world.owner)
    await world.archive_group(world.owner, solo["id"])
    after_archive = await _get(world, world.owner)
    assert after_archive["operatingGroupCount"] == 0
    assert after_archive["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}


@pytest.mark.asyncio
async def test_live_system_settings_update_capacity_on_next_read(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")

    before = await _get(world, member)
    assert before["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}

    world.capacity.max_active_members = 60
    world.capacity.max_group_members = 20

    after = await _get(world, member)
    assert after["capacity"] == {"maxActiveMembers": 60, "maxGroupMembers": 20}

    listed = await _list(world, member)
    assert listed["items"][0]["capacity"] == {"maxActiveMembers": 60, "maxGroupMembers": 20}


@pytest.mark.asyncio
async def test_joined_removed_and_group_changed_membership_updates_next_read(monkeypatch) -> None:
    world = World(monkeypatch)
    group = await world.create_group(world.owner, "Young adults", world.owner)
    token = await world.invite(world.owner, policy="direct")
    newcomer = world.end_users.add()

    # Direct admission returns Fellowship object with live counts, capacity, and myGroup: null.
    admitted = await world.join(newcomer, token)
    assert admitted["outcome"] == "admitted"
    assert admitted["fellowship"]["activeMemberCount"] == 2
    assert admitted["fellowship"]["operatingGroupCount"] == 1
    assert admitted["fellowship"]["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}
    assert admitted["fellowship"]["myGroup"] is None

    # Assigning newcomer to a Group updates myGroup on the next read (Owner + newcomer = 2).
    await world.assign(world.owner, group["id"], newcomer)
    grouped = await _get(world, newcomer)
    assert grouped["myGroup"] == {"id": group["id"], "name": "Young adults", "memberCount": 2, "isGroupLeader": False}

    # Unassigning newcomer clears myGroup on the next read.
    await world.move(world.owner, newcomer, None)
    unassigned = await _get(world, newcomer)
    assert unassigned["myGroup"] is None

    # Removing newcomer decreases activeMemberCount for the Owner and denies newcomer.
    await world.remove(world.owner, newcomer)
    owner_view = await _get(world, world.owner)
    assert owner_view["activeMemberCount"] == 1

    world.act_as(newcomer)
    with pytest.raises(ForbiddenException) as denied:
        await get_fellowship(fellowship_id=world.fellowship_id, fellowship_service=world.fellowship_service)
    assert denied.value.error_code == FellowshipErrorCode.NOT_MEMBER.value


@pytest.mark.asyncio
async def test_primary_preference_switcher_patch_and_covenant_preserve_metadata(monkeypatch) -> None:
    world = World(monkeypatch)
    group = await world.create_group(world.owner, "Young adults", world.owner)

    world.act_as(world.owner)
    second = (
        await create_fellowship(
            request=CreateFellowshipRequest(name="Riverside", discoverability="private", covenant_accepted=True), fellowship_service=world.fellowship_service
        )
    ).model_dump(mode="json", by_alias=True)
    second_id = UUID(second["id"])

    switched = (
        await set_primary_fellowship(request=SetPrimaryFellowshipRequest(fellowship_id=world.fellowship_id), fellowship_service=world.fellowship_service)
    ).model_dump(mode="json", by_alias=True)
    assert switched["primaryFellowshipId"] == str(world.fellowship_id)
    by_id = {item["id"]: item for item in switched["items"]}
    assert by_id[str(world.fellowship_id)]["isPrimary"] is True
    assert by_id[str(world.fellowship_id)]["myGroup"] == {"id": group["id"], "name": "Young adults", "memberCount": 1, "isGroupLeader": True}
    assert by_id[str(second_id)]["isPrimary"] is False
    assert by_id[str(second_id)]["operatingGroupCount"] == 0
    assert by_id[str(second_id)]["myGroup"] is None

    patched = (
        await update_fellowship_settings(
            fellowship_id=world.fellowship_id, request=UpdateFellowshipSettingsRequest(description="Updated intro"), fellowship_service=world.fellowship_service
        )
    ).model_dump(mode="json", by_alias=True)
    assert patched["activeMemberCount"] == 1
    assert patched["operatingGroupCount"] == 1
    assert patched["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}
    assert patched["myGroup"]["isGroupLeader"] is True

    covenant = (await accept_fellowship_covenant(fellowship_id=world.fellowship_id, fellowship_service=world.fellowship_service)).model_dump(
        mode="json", by_alias=True
    )
    assert covenant["activeMemberCount"] == 1
    assert covenant["operatingGroupCount"] == 1
    assert covenant["capacity"] == {"maxActiveMembers": 50, "maxGroupMembers": 15}
    assert covenant["myGroup"]["id"] == group["id"]
