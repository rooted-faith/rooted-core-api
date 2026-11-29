"""Group access rules that content authorization (ROO-131 onwards) builds on."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import FellowshipRole
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember
from portal.domain.fellowship.policies import can_interact_in_group, can_read_group_content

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
