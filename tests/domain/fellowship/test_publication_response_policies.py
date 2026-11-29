"""Who may read and add comments, pray for a Prayer request, and mark its outcome (ROO-133)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import AudienceScope, CommentStatus, FellowshipRole, PrayerOutcome, PublicationKind, PublicationStatus
from portal.domain.fellowship.entities import FellowshipMember, Publication, PublicationComment
from portal.domain.fellowship.publication_policies import (
    can_comment,
    can_pray,
    can_read_publication,
    can_read_responses,
    can_update_prayer_outcome,
    can_withdraw_comment,
    may_publish_publicly,
)
from tests.domain.fellowship.test_publication_policies import (
    ADMIN,
    FELLOWSHIP_ID,
    LEADER_A,
    MEMBER_A,
    MEMBER_B,
    NOW,
    OWNER,
    UNASSIGNED,
    A,
    B,
    group,
    member,
    publication,
)

PRAYER = PublicationKind.PRAYER
EVERYONE = [OWNER, ADMIN, LEADER_A, MEMBER_A, MEMBER_B, UNASSIGNED]


def prayer(author: FellowshipMember | None, groups=(), status=PublicationStatus.ACTIVE, outcome=PrayerOutcome.ONGOING) -> Publication:
    return publication(author, kind=PRAYER, groups=groups, status=status).model_copy(update={"prayer_outcome": outcome})


def comment(author: FellowshipMember, status=CommentStatus.ACTIVE) -> PublicationComment:
    return PublicationComment(
        id=uuid4(),
        publication_id=uuid4(),
        fellowship_id=FELLOWSHIP_ID,
        author_user_id=author.user_id,
        author_membership_id=author.membership_id,
        body="Praying with you",
        status=status,
        created_at=NOW,
    )


# --- Reading comment threads --------------------------------------------------------------


@pytest.mark.parametrize("reader", EVERYONE)
def test_everyone_in_the_fellowship_reads_responses_to_fellowship_wide_content(reader) -> None:
    assert can_read_responses(reader, publication(MEMBER_A), [])


def test_group_responses_follow_the_audience() -> None:
    item = publication(MEMBER_A, groups=[A])

    assert {person.membership_id for person in EVERYONE if can_read_responses(person, item, [A])} == {
        OWNER.membership_id,
        ADMIN.membership_id,
        LEADER_A.membership_id,
        MEMBER_A.membership_id,
    }


def test_the_own_content_path_after_a_transfer_does_not_open_the_old_groups_thread() -> None:
    author = member(FellowshipRole.MEMBER, group_id=A.id)
    item = publication(author, groups=[A])
    transferred = author.model_copy(update={"group_id": B.id})

    assert can_read_publication(transferred, item, [A])
    assert not can_read_responses(transferred, item, [A])


def test_the_author_of_a_hidden_publication_reads_it_but_not_its_thread() -> None:
    item = publication(MEMBER_A, status=PublicationStatus.HIDDEN)

    assert can_read_publication(MEMBER_A, item, [])
    assert not can_read_responses(MEMBER_A, item, [])
    assert can_read_responses(OWNER, item, [])


def test_nobody_reads_responses_after_withdrawal_or_departure() -> None:
    withdrawn = publication(MEMBER_A, status=PublicationStatus.WITHDRAWN)

    assert not any(can_read_responses(person, withdrawn, []) for person in EVERYONE)
    assert not can_read_responses(None, publication(MEMBER_A), [])
    assert not can_read_responses(member(FellowshipRole.OWNER, fellowship_id=uuid4()), publication(MEMBER_A), [])


def test_managers_read_archived_group_threads() -> None:
    archived = group(archived=True)
    item = publication(member(FellowshipRole.MEMBER), groups=[archived])

    assert can_read_responses(OWNER, item, [archived])
    assert can_read_responses(ADMIN, item, [archived])


# --- Commenting ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [PublicationKind.POST, PublicationKind.SHARE, PublicationKind.ANNOUNCEMENT, PRAYER])
def test_readers_of_the_thread_comment_on_every_kind(kind) -> None:
    item = publication(OWNER, kind=kind, groups=[A])

    assert can_comment(MEMBER_A, item, [A])
    assert not can_comment(MEMBER_B, item, [A])


def test_archived_or_partly_archived_audiences_refuse_comments_even_from_managers() -> None:
    archived = group(archived=True)
    only_archived = publication(OWNER, groups=[archived])
    mixed = publication(OWNER, groups=[A, archived])

    assert not can_comment(OWNER, only_archived, [archived])
    assert not can_comment(OWNER, mixed, [A, archived])
    assert can_read_responses(MEMBER_A, mixed, [A, archived])
    assert not can_comment(MEMBER_A, mixed, [A, archived])


def test_hidden_publications_refuse_comments() -> None:
    assert not can_comment(OWNER, publication(MEMBER_A, status=PublicationStatus.HIDDEN), [])


def test_only_the_comment_author_withdraws_it_while_still_holding_that_membership() -> None:
    own = comment(MEMBER_A)

    assert can_withdraw_comment(MEMBER_A, own)
    assert not can_withdraw_comment(OWNER, own)
    assert not can_withdraw_comment(MEMBER_A.model_copy(update={"membership_id": uuid4()}), own)
    assert not can_withdraw_comment(None, own)
    assert not can_withdraw_comment(MEMBER_A, comment(MEMBER_A, status=CommentStatus.WITHDRAWN))


# --- Praying ------------------------------------------------------------------------------


def test_readers_pray_for_an_ongoing_prayer_request_in_their_audience() -> None:
    item = prayer(MEMBER_A, groups=[A])

    assert can_pray(LEADER_A, item, [A])
    assert can_pray(OWNER, item, [A])
    assert not can_pray(MEMBER_B, item, [A])


def test_only_prayer_requests_take_prayer() -> None:
    assert not can_pray(OWNER, publication(MEMBER_A), [])


def test_answered_archived_and_hidden_prayer_requests_take_no_new_prayer() -> None:
    archived = group(archived=True)

    assert not can_pray(OWNER, prayer(MEMBER_A, outcome=PrayerOutcome.ANSWERED), [])
    assert not can_pray(OWNER, prayer(MEMBER_A, groups=[archived]), [archived])
    assert not can_pray(OWNER, prayer(MEMBER_A, status=PublicationStatus.HIDDEN), [])


def test_the_author_marks_the_outcome_while_they_could_still_edit() -> None:
    author = member(FellowshipRole.MEMBER, group_id=A.id)
    item = prayer(author, groups=[A])

    assert can_update_prayer_outcome(author, item, [A])
    assert not can_update_prayer_outcome(OWNER, item, [A])
    assert not can_update_prayer_outcome(author.model_copy(update={"group_id": B.id}), item, [A])
    assert not can_update_prayer_outcome(author, prayer(author, groups=[group(archived=True)]), [group(archived=True)])
    assert not can_update_prayer_outcome(author, prayer(author, status=PublicationStatus.HIDDEN), [])
    assert not can_update_prayer_outcome(author, publication(author), [])


# --- Public publication -------------------------------------------------------------------


@pytest.mark.parametrize("kind", [PRAYER, PublicationKind.SHARE])
def test_prayer_requests_and_shares_are_never_public(kind) -> None:
    assert not may_publish_publicly(OWNER, kind, AudienceScope.FELLOWSHIP)


@pytest.mark.parametrize("kind", [PublicationKind.POST, PublicationKind.ANNOUNCEMENT])
def test_owners_and_admins_may_make_fellowship_wide_posts_and_announcements_public(kind) -> None:
    assert may_publish_publicly(OWNER, kind, AudienceScope.FELLOWSHIP)
    assert may_publish_publicly(ADMIN, kind, AudienceScope.FELLOWSHIP)
    assert not may_publish_publicly(ADMIN, kind, AudienceScope.GROUPS)
    assert not may_publish_publicly(LEADER_A, kind, AudienceScope.FELLOWSHIP)
    assert not may_publish_publicly(None, kind, AudienceScope.FELLOWSHIP)
