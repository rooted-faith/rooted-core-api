"""Who may publish, read, edit, withdraw, hide, and pin Posts, Shares, and Announcements (ROO-131)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import AudienceScope, FellowshipRole, PublicationKind, PublicationStatus, PublicationVisibility
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, Publication
from portal.domain.fellowship.publication_policies import (
    can_edit_publication,
    can_hide_publication,
    can_pin_publication,
    can_read_publication,
    can_read_publicly,
    can_withdraw_publication,
    may_publish,
    may_publish_publicly,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
FELLOWSHIP_ID = uuid4()
POST, SHARE, ANNOUNCEMENT = PublicationKind.POST, PublicationKind.SHARE, PublicationKind.ANNOUNCEMENT
WIDE, GROUPS = AudienceScope.FELLOWSHIP, AudienceScope.GROUPS


def group(*, archived: bool = False, fellowship_id=FELLOWSHIP_ID) -> FellowshipGroup:
    return FellowshipGroup(id=uuid4(), fellowship_id=fellowship_id, name="G", archived_at=NOW if archived else None, created_at=NOW)


def member(role: FellowshipRole, group_id=None, fellowship_id=FELLOWSHIP_ID) -> FellowshipMember:
    return FellowshipMember(membership_id=uuid4(), fellowship_id=fellowship_id, user_id=uuid4(), role=role, group_id=group_id, joined_at=NOW)


def publication(author: FellowshipMember | None, kind=POST, groups=(), status=PublicationStatus.ACTIVE) -> Publication:
    return Publication(
        id=uuid4(),
        fellowship_id=FELLOWSHIP_ID,
        kind=kind,
        author_user_id=None if author is None else author.user_id,
        author_membership_id=None if author is None else author.membership_id,
        body="text",
        audience_scope=GROUPS if groups else WIDE,
        audience_group_ids=[item.id for item in groups],
        status=status,
        created_at=NOW,
    )


A, B = group(), group()
OWNER, ADMIN = member(FellowshipRole.OWNER), member(FellowshipRole.ADMIN)
LEADER_A = member(FellowshipRole.GROUP_LEADER, group_id=A.id)
MEMBER_A, MEMBER_B = member(FellowshipRole.MEMBER, group_id=A.id), member(FellowshipRole.MEMBER, group_id=B.id)
UNASSIGNED = member(FellowshipRole.MEMBER)


# --- Publishing ---------------------------------------------------------------------------


@pytest.mark.parametrize("person", [OWNER, ADMIN, LEADER_A, MEMBER_A, UNASSIGNED])
@pytest.mark.parametrize("kind", [POST, SHARE])
def test_everyone_may_publish_posts_and_shares_fellowship_wide(person, kind) -> None:
    assert may_publish(person, kind, WIDE, [])


@pytest.mark.parametrize("kind", [POST, SHARE])
def test_members_and_leaders_may_target_only_their_own_single_group(kind) -> None:
    assert may_publish(MEMBER_A, kind, GROUPS, [A]) and may_publish(LEADER_A, kind, GROUPS, [A])
    assert not may_publish(MEMBER_A, kind, GROUPS, [B])
    assert not may_publish(MEMBER_A, kind, GROUPS, [A, B])
    assert not may_publish(LEADER_A, kind, GROUPS, [A, B])
    assert not may_publish(UNASSIGNED, kind, GROUPS, [A])


@pytest.mark.parametrize("manager", [OWNER, ADMIN])
@pytest.mark.parametrize("kind", [POST, SHARE, ANNOUNCEMENT])
def test_owners_and_admins_may_target_any_operating_groups_of_their_fellowship(manager, kind) -> None:
    assert may_publish(manager, kind, WIDE, [])
    assert may_publish(manager, kind, GROUPS, [A]) and may_publish(manager, kind, GROUPS, [A, B])
    assert not may_publish(manager, kind, GROUPS, [A, group(archived=True)])
    assert not may_publish(manager, kind, GROUPS, [group(fellowship_id=uuid4())])


def test_announcements_belong_to_managers_and_to_group_leaders_for_their_own_group() -> None:
    assert may_publish(LEADER_A, ANNOUNCEMENT, GROUPS, [A])
    assert not may_publish(LEADER_A, ANNOUNCEMENT, WIDE, [])
    assert not may_publish(LEADER_A, ANNOUNCEMENT, GROUPS, [B])
    assert not may_publish(MEMBER_A, ANNOUNCEMENT, GROUPS, [A])
    assert not may_publish(MEMBER_A, ANNOUNCEMENT, WIDE, [])


def test_gatherings_are_organized_like_announcements() -> None:
    gathering = PublicationKind.GATHERING

    assert may_publish(OWNER, gathering, WIDE, [])
    assert may_publish(ADMIN, gathering, GROUPS, [A, B])
    assert may_publish(LEADER_A, gathering, GROUPS, [A])
    assert not may_publish(LEADER_A, gathering, WIDE, [])
    assert not may_publish(LEADER_A, gathering, GROUPS, [B])
    assert not may_publish(MEMBER_A, gathering, GROUPS, [A])
    assert not may_publish(UNASSIGNED, gathering, WIDE, [])


@pytest.mark.parametrize("kind", list(PublicationKind))
def test_only_posts_announcements_and_gatherings_may_ever_be_public(kind) -> None:
    eligible = kind in {POST, ANNOUNCEMENT, PublicationKind.GATHERING}

    assert may_publish_publicly(OWNER, kind, WIDE) is eligible
    assert not may_publish_publicly(OWNER, kind, GROUPS)
    assert not may_publish_publicly(LEADER_A, kind, WIDE)


@pytest.mark.parametrize("status", list(PublicationStatus))
@pytest.mark.parametrize("kind", list(PublicationKind))
@pytest.mark.parametrize("visibility", list(PublicationVisibility))
def test_only_active_public_fellowship_wide_eligible_kinds_are_publicly_readable(status, kind, visibility) -> None:
    wide = publication(OWNER, kind=kind, status=status).model_copy(update={"visibility": visibility})
    grouped = publication(OWNER, kind=kind, groups=[A], status=status).model_copy(update={"visibility": visibility})
    expected = visibility == PublicationVisibility.PUBLIC and status == PublicationStatus.ACTIVE and kind in {POST, ANNOUNCEMENT, PublicationKind.GATHERING}

    assert can_read_publicly(wide) is expected
    assert not can_read_publicly(grouped)


def test_an_owner_or_admin_leading_a_group_keeps_manager_reach() -> None:
    leading_admin = member(FellowshipRole.ADMIN, group_id=A.id)
    assert may_publish(leading_admin, ANNOUNCEMENT, GROUPS, [B])


def test_no_membership_publishes_nothing() -> None:
    assert not may_publish(None, POST, WIDE, [])


# --- Reading ------------------------------------------------------------------------------


def test_group_content_reaches_only_current_group_members_and_managers() -> None:
    item = publication(MEMBER_A, groups=[A])
    readers = {name for name, person in _people().items() if can_read_publication(person, item, [A])}
    assert readers == {"owner", "admin", "leader_a", "member_a"}


def test_fellowship_wide_content_reaches_every_current_member_but_no_outsider() -> None:
    item = publication(MEMBER_A)
    assert all(can_read_publication(person, item, []) for person in _people().values())
    assert not can_read_publication(member(FellowshipRole.OWNER, fellowship_id=uuid4()), item, [])
    assert not can_read_publication(None, item, [])


def test_a_transferred_author_still_reads_their_own_former_group_publication_only() -> None:
    mine, theirs = publication(MEMBER_A, groups=[A]), publication(LEADER_A, groups=[A])
    transferred = MEMBER_A.model_copy(update={"group_id": B.id})
    assert can_read_publication(transferred, mine, [A])
    assert not can_read_publication(transferred, theirs, [A])


def test_archived_group_history_is_for_managers_and_its_authors() -> None:
    archived = A.model_copy(update={"archived_at": NOW})
    item = publication(MEMBER_A, groups=[archived])
    released_author = MEMBER_A.model_copy(update={"group_id": None})
    assert can_read_publication(OWNER, item, [archived])
    assert can_read_publication(released_author, item, [archived])
    assert not can_read_publication(UNASSIGNED, item, [archived])


def test_hidden_content_stays_with_managers_and_its_author_and_withdrawn_content_with_nobody() -> None:
    hidden = publication(MEMBER_A, status=PublicationStatus.HIDDEN)
    assert {name for name, person in _people().items() if can_read_publication(person, hidden, [])} == {"owner", "admin", "member_a"}
    withdrawn = publication(MEMBER_A, status=PublicationStatus.WITHDRAWN)
    assert not any(can_read_publication(person, withdrawn, []) for person in _people().values())


# --- Editing, withdrawal, hiding, pinning -------------------------------------------------


def test_only_the_author_edits_and_only_while_they_could_still_publish_it() -> None:
    item = publication(MEMBER_A, groups=[A])
    assert can_edit_publication(MEMBER_A, item, [A])
    assert not can_edit_publication(OWNER, item, [A])
    assert not can_edit_publication(MEMBER_A.model_copy(update={"group_id": B.id}), item, [A])
    assert not can_edit_publication(MEMBER_A, item, [A.model_copy(update={"archived_at": NOW})])
    assert not can_edit_publication(MEMBER_A, publication(MEMBER_A, status=PublicationStatus.HIDDEN), [])


def test_withdrawal_is_the_authors_own_even_after_transfer_archive_or_hiding() -> None:
    hidden = publication(MEMBER_A, groups=[A], status=PublicationStatus.HIDDEN)
    assert can_withdraw_publication(MEMBER_A.model_copy(update={"group_id": B.id}), hidden)
    assert not can_withdraw_publication(OWNER, hidden)
    assert not can_withdraw_publication(MEMBER_A, publication(MEMBER_A, status=PublicationStatus.WITHDRAWN))


def test_group_leaders_hide_only_publications_addressed_solely_to_their_group() -> None:
    assert can_hide_publication(LEADER_A, publication(MEMBER_A, groups=[A]), [A])
    assert not can_hide_publication(LEADER_A, publication(OWNER, groups=[A, B]), [A, B])
    assert not can_hide_publication(LEADER_A, publication(MEMBER_A), [])
    assert not can_hide_publication(MEMBER_A, publication(MEMBER_B, groups=[A]), [A])
    assert can_hide_publication(ADMIN, publication(OWNER, groups=[A, B]), [A, B])
    assert can_hide_publication(OWNER, publication(MEMBER_A), [])


def test_pinning_follows_announcement_publishing_scope() -> None:
    own_group = publication(LEADER_A, kind=ANNOUNCEMENT, groups=[A])
    wide = publication(OWNER, kind=ANNOUNCEMENT)
    assert can_pin_publication(LEADER_A, own_group, [A]) and can_pin_publication(ADMIN, own_group, [A])
    assert not can_pin_publication(LEADER_A, wide, [])
    assert not can_pin_publication(MEMBER_A, own_group, [A])
    assert not can_pin_publication(OWNER, publication(OWNER), [])


def _people() -> dict[str, FellowshipMember]:
    return {"owner": OWNER, "admin": ADMIN, "leader_a": LEADER_A, "member_a": MEMBER_A, "member_b": MEMBER_B, "unassigned": UNASSIGNED}
