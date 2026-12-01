"""Group access rules that content authorization (ROO-131 onwards) builds on."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import DirectoryScope, FellowshipRole
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember
from portal.domain.fellowship.policies import can_interact_in_group, can_manage_care, can_read_group_content, can_read_group_directory, directory_scope

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
FELLOWSHIP_ID = uuid4()


def group(*, archived: bool = False, fellowship_id=FELLOWSHIP_ID) -> FellowshipGroup:
    return FellowshipGroup(id=uuid4(), fellowship_id=fellowship_id, name="A", archived_at=NOW if archived else None, created_at=NOW)


def member(role: FellowshipRole, group_id=None, fellowship_id=FELLOWSHIP_ID) -> FellowshipMember:
    return FellowshipMember(membership_id=uuid4(), fellowship_id=fellowship_id, user_id=uuid4(), role=role, group_id=group_id, joined_at=NOW)


@pytest.mark.parametrize("role", [FellowshipRole.OWNER, FellowshipRole.ADMIN])
def test_owners_and_admins_read_every_group_including_archived_but_interact_only_with_operating_ones(role) -> None:
    operating, archived = group(), group(archived=True)
    manager = member(role)

    assert can_read_group_content(manager, operating) and can_read_group_content(manager, archived)
    assert can_interact_in_group(manager, operating)
    assert not can_interact_in_group(manager, archived)


@pytest.mark.parametrize("role", [FellowshipRole.GROUP_LEADER, FellowshipRole.MEMBER])
def test_leaders_and_members_reach_only_their_current_operating_group(role) -> None:
    own, other = group(), group()
    person = member(role, group_id=own.id)

    assert can_read_group_content(person, own) and can_interact_in_group(person, own)
    assert not can_read_group_content(person, other)
    assert not can_interact_in_group(person, other)


def test_unassigned_members_and_former_members_reach_no_group() -> None:
    target = group()

    assert not can_read_group_content(member(FellowshipRole.MEMBER), target)
    assert not can_read_group_content(None, target)
    assert not can_interact_in_group(None, target)


def test_archived_group_history_is_not_readable_by_ordinary_members() -> None:
    archived = group(archived=True)
    person = member(FellowshipRole.MEMBER, group_id=archived.id)

    assert not can_read_group_content(person, archived)
    assert not can_interact_in_group(person, archived)


def test_a_membership_never_reaches_another_fellowships_group() -> None:
    foreign = group(fellowship_id=uuid4())

    assert not can_read_group_content(member(FellowshipRole.OWNER), foreign)
    assert not can_interact_in_group(member(FellowshipRole.MEMBER, group_id=foreign.id), foreign)


# --- Member care (ROO-141) ----------------------------------------------------------------


@pytest.mark.parametrize("role", [FellowshipRole.OWNER, FellowshipRole.ADMIN])
def test_owners_and_admins_manage_care_of_every_other_member_grouped_or_not(role) -> None:
    manager = member(role)

    assert can_manage_care(manager, member(FellowshipRole.MEMBER))
    assert can_manage_care(manager, member(FellowshipRole.GROUP_LEADER, group_id=uuid4()))


def test_group_leaders_manage_care_only_inside_their_own_group() -> None:
    group_id = uuid4()
    leader = member(FellowshipRole.GROUP_LEADER, group_id=group_id)

    assert can_manage_care(leader, member(FellowshipRole.MEMBER, group_id=group_id))
    assert not can_manage_care(leader, member(FellowshipRole.MEMBER, group_id=uuid4()))
    assert not can_manage_care(leader, member(FellowshipRole.MEMBER))


def test_members_never_manage_care_and_nobody_manages_their_own() -> None:
    group_id = uuid4()
    for manager in (member(FellowshipRole.OWNER), member(FellowshipRole.GROUP_LEADER, group_id=group_id)):
        assert not can_manage_care(manager, manager)
    assert not can_manage_care(member(FellowshipRole.MEMBER, group_id=group_id), member(FellowshipRole.MEMBER, group_id=group_id))
    assert not can_manage_care(None, member(FellowshipRole.MEMBER))


def test_care_authority_never_crosses_fellowships() -> None:
    assert not can_manage_care(member(FellowshipRole.OWNER), member(FellowshipRole.MEMBER, fellowship_id=uuid4()))


# --- Directory (ROO-190) ----------------------------------------------------------------


@pytest.mark.parametrize("role", [FellowshipRole.OWNER, FellowshipRole.ADMIN])
def test_owners_and_admins_read_the_whole_directory_with_or_without_a_group(role) -> None:
    own, other, archived = group(), group(), group(archived=True)

    for manager in (member(role), member(role, group_id=own.id)):
        assert directory_scope(manager) == DirectoryScope.FELLOWSHIP
        assert all(can_read_group_directory(manager, target) for target in (own, other, archived))


@pytest.mark.parametrize("role", [FellowshipRole.GROUP_LEADER, FellowshipRole.MEMBER])
def test_leaders_and_members_read_only_their_own_operating_group_in_the_directory(role) -> None:
    own, other = group(), group()
    person = member(role, group_id=own.id)

    assert directory_scope(person) == DirectoryScope.GROUP
    assert can_read_group_directory(person, own)
    assert not can_read_group_directory(person, other)
    assert not can_read_group_directory(member(role, group_id=other.id), group(archived=True))


def test_unassigned_members_read_no_directory_entry() -> None:
    unassigned = member(FellowshipRole.MEMBER)

    assert directory_scope(unassigned) == DirectoryScope.NONE
    assert not can_read_group_directory(unassigned, group())


def test_the_directory_never_reaches_another_fellowships_group() -> None:
    foreign = group(fellowship_id=uuid4())

    assert not can_read_group_directory(member(FellowshipRole.OWNER), foreign)
    assert not can_read_group_directory(member(FellowshipRole.MEMBER, group_id=foreign.id), foreign)
