"""Publication authorization: who may publish, read, edit, withdraw, hide, report, pin, comment, pray, and RSVP (ADR 0017, ROO-131-ROO-145).

Every rule takes the caller's *current* membership (None after departure or removal, which ends all
internal-content access) and the publication's audience Groups as loaded from the same Fellowship.
The list query in the publication repository must agree with `can_read_publication`, and its public
list with `can_read_publicly`. Public reading grants no interaction: every response and change still
needs a current membership.

Responses (comments and prayer) follow the audience, not the author's own-content path: an author
transferred out of a Group still reads and withdraws their publication there, but not its thread.
"""

from typing import Optional, Sequence

from portal.domain.fellowship.constants import (
    FELLOWSHIP_MANAGER_ROLES,
    ORGANIZER_PUBLICATION_KINDS,
    PUBLIC_PUBLICATION_KINDS,
    AudienceScope,
    CommentStatus,
    GroupStatus,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
    PublicationVisibility,
)
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, Publication, PublicationComment, PublicationReader
from portal.domain.fellowship.policies import can_interact_in_group, can_read_group_content


def _is_manager(member: FellowshipMember) -> bool:
    return member.role in FELLOWSHIP_MANAGER_ROLES


def is_author(member: Optional[FellowshipMember], publication: Publication) -> bool:
    """Authorship belongs to the membership it was written under: after leaving and rejoining, old publications are no longer "own"."""
    return member is not None and publication.author_membership_id is not None and publication.author_membership_id == member.membership_id


def may_publish(member: Optional[FellowshipMember], kind: PublicationKind, scope: AudienceScope, groups: Sequence[FellowshipGroup]) -> bool:
    """Whether `member` may address a new `kind` publication to this audience.

    Owners/Admins: any audience of operating Groups. Group Leaders and Members: the whole Fellowship
    or their own single Group; only a Group Leader's own Group for Announcements and Gatherings.
    Unassigned Members publish Fellowship-wide only.
    """
    if member is None:
        return False
    if scope == AudienceScope.FELLOWSHIP:
        return not groups and (kind not in ORGANIZER_PUBLICATION_KINDS or _is_manager(member))
    if not groups or not all(can_interact_in_group(member, group) for group in groups):
        return False
    if _is_manager(member):
        return True
    if len(groups) != 1:
        return False
    return kind not in ORGANIZER_PUBLICATION_KINDS or member.is_group_leader


def is_publicly_publishable(kind: PublicationKind, scope: AudienceScope) -> bool:
    """Only Fellowship-wide Posts, Announcements, and Gatherings can ever be public; Prayer requests, Shares, and Group audiences never."""
    return scope == AudienceScope.FELLOWSHIP and kind in PUBLIC_PUBLICATION_KINDS


def may_publish_publicly(member: Optional[FellowshipMember], kind: PublicationKind, scope: AudienceScope) -> bool:
    """Public reading is for Owners/Admins' Fellowship-wide Posts, Announcements, and Gatherings only (on top of `may_publish`)."""
    return member is not None and _is_manager(member) and is_publicly_publishable(kind, scope)


def can_read_publicly(publication: Publication) -> bool:
    """Anyone, signed in or not, reads an active public publication; hidden, withdrawn, and internal ones are not found.

    Kind and audience are checked again so a row that somehow broke the publishing rule is never served.
    Fellowship discoverability plays no part.
    """
    return (
        publication.visibility == PublicationVisibility.PUBLIC
        and publication.status == PublicationStatus.ACTIVE
        and is_publicly_publishable(publication.kind, publication.audience_scope)
    )


def can_read_responses(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Managers read every thread not withdrawn; others read the threads of active content in their current audience."""
    if member is None or member.fellowship_id != publication.fellowship_id or publication.status == PublicationStatus.WITHDRAWN:
        return False
    if _is_manager(member):
        return True
    if publication.status != PublicationStatus.ACTIVE:
        return False
    if publication.audience_scope == AudienceScope.FELLOWSHIP:
        return True
    return any(can_read_group_content(member, group) for group in groups)


def can_read_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Everyone who reads the thread, plus the author's own-content path while still a member (after transfer, archive, or hiding)."""
    return can_read_responses(member, publication, groups) or (is_author(member, publication) and publication.status != PublicationStatus.WITHDRAWN)


def publication_reader(member: FellowshipMember, groups: Sequence[FellowshipGroup]) -> PublicationReader:
    """The list-query form of `can_read_publication` for one current member, given the Fellowship's Groups."""
    return PublicationReader(
        fellowship_id=member.fellowship_id,
        user_id=member.user_id,
        membership_id=member.membership_id,
        reads_everything=_is_manager(member),
        group_ids=[group.id for group in groups if can_read_group_content(member, group)],
    )


def can_edit_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """The author edits active content they could still publish to the same audience: not after transfer, demotion, or archive."""
    return (
        is_author(member, publication)
        and publication.status == PublicationStatus.ACTIVE
        and may_publish(member, publication.kind, publication.audience_scope, groups)
    )


def can_withdraw_publication(member: Optional[FellowshipMember], publication: Publication) -> bool:
    """Only the author withdraws, while still a member: including after transfer, archive, or hiding."""
    return is_author(member, publication) and publication.status != PublicationStatus.WITHDRAWN


def can_hide_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Owners/Admins hide anything in the Fellowship; a Group Leader only what is addressed solely to the operating Group they lead."""
    if member is None or member.fellowship_id != publication.fellowship_id or publication.status == PublicationStatus.WITHDRAWN:
        return False
    if _is_manager(member):
        return True
    if publication.audience_scope != AudienceScope.GROUPS or len(groups) != 1:
        return False
    (group,) = groups
    return member.is_group_leader and member.group_id == group.id and group.status == GroupStatus.ACTIVE


def can_report_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Any current member who reads a publication reports it, except its author. Reporting grants no further access.

    A Group Leader who may not hide a multi-Group or Fellowship-wide publication reports it instead.
    """
    return can_read_publication(member, publication, groups) and not is_author(member, publication)


def can_pin_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Pin or unpin an active Announcement within the audience the caller may announce to."""
    return (
        publication.kind == PublicationKind.ANNOUNCEMENT
        and publication.status == PublicationStatus.ACTIVE
        and may_publish(member, publication.kind, publication.audience_scope, groups)
    )


def _accepts_responses(publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Only active publications whose audience Groups all still operate take new comments and prayer."""
    return publication.status == PublicationStatus.ACTIVE and all(group.status == GroupStatus.ACTIVE for group in groups)


def can_comment(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Anyone who reads the thread comments, unless the publication is hidden or any audience Group is archived."""
    return can_read_responses(member, publication, groups) and _accepts_responses(publication, groups)


def is_comment_author(member: Optional[FellowshipMember], comment: PublicationComment) -> bool:
    """Like publication authorship, a comment belongs to the membership it was written under."""
    return member is not None and comment.author_membership_id is not None and comment.author_membership_id == member.membership_id


def can_withdraw_comment(member: Optional[FellowshipMember], comment: PublicationComment) -> bool:
    """Only the comment's author withdraws it, while it is still active."""
    return is_comment_author(member, comment) and comment.status == CommentStatus.ACTIVE


def can_pray(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Mark "prayed" on an ongoing Prayer request the caller could comment on."""
    return publication.kind == PublicationKind.PRAYER and publication.prayer_outcome == PrayerOutcome.ONGOING and can_comment(member, publication, groups)


def can_update_prayer_outcome(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """The author marks their Prayer request answered (or ongoing again) while they could still edit it."""
    return publication.kind == PublicationKind.PRAYER and can_edit_publication(member, publication, groups)


def can_rsvp(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Answer a One-time gathering the caller could comment on. Regular gatherings never take RSVPs."""
    return publication.is_one_time_gathering and can_comment(member, publication, groups)
