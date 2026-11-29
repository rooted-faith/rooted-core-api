"""Publication authorization: who may publish, read, edit, withdraw, hide, and pin (ADR 0017, ROO-131).

Every rule takes the caller's *current* membership (None after departure or removal, which ends all
internal-content access) and the publication's audience Groups as loaded from the same Fellowship.
The list query in the publication repository must agree with `can_read_publication`.
"""

from typing import Optional, Sequence

from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, AudienceScope, GroupStatus, PublicationKind, PublicationStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, Publication, PublicationReader
from portal.domain.fellowship.policies import can_interact_in_group, can_read_group_content


def _is_manager(member: FellowshipMember) -> bool:
    return member.role in FELLOWSHIP_MANAGER_ROLES


def is_author(member: Optional[FellowshipMember], publication: Publication) -> bool:
    """Authorship belongs to the membership it was written under: after leaving and rejoining, old publications are no longer "own"."""
    return member is not None and publication.author_membership_id is not None and publication.author_membership_id == member.membership_id


def may_publish(member: Optional[FellowshipMember], kind: PublicationKind, scope: AudienceScope, groups: Sequence[FellowshipGroup]) -> bool:
    """Whether `member` may address a new `kind` publication to this audience.

    Owners/Admins: any audience of operating Groups. Group Leaders and Members: the whole Fellowship
    or their own single Group; only a Group Leader's own Group for Announcements. Unassigned
    Members publish Fellowship-wide only.
    """
    if member is None:
        return False
    if scope == AudienceScope.FELLOWSHIP:
        return not groups and (kind != PublicationKind.ANNOUNCEMENT or _is_manager(member))
    if not groups or not all(can_interact_in_group(member, group) for group in groups):
        return False
    if _is_manager(member):
        return True
    if len(groups) != 1:
        return False
    return kind != PublicationKind.ANNOUNCEMENT or member.is_group_leader


def can_read_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Managers read everything not withdrawn; authors read their own while still members; others read active content in their audience."""
    if member is None or member.fellowship_id != publication.fellowship_id or publication.status == PublicationStatus.WITHDRAWN:
        return False
    if _is_manager(member) or is_author(member, publication):
        return True
    if publication.status != PublicationStatus.ACTIVE:
        return False
    if publication.audience_scope == AudienceScope.FELLOWSHIP:
        return True
    return any(can_read_group_content(member, group) for group in groups)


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


def can_pin_publication(member: Optional[FellowshipMember], publication: Publication, groups: Sequence[FellowshipGroup]) -> bool:
    """Pin or unpin an active Announcement within the audience the caller may announce to."""
    return (
        publication.kind == PublicationKind.ANNOUNCEMENT
        and publication.status == PublicationStatus.ACTIVE
        and may_publish(member, publication.kind, publication.audience_scope, groups)
    )
