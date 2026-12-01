"""Group access and Member care rules shared by Group administration, content, and care authorization.

A person reaches a Group only through a current membership: departure and removal end every
internal-content path. The author's own-publication exception after a transfer is a content rule
and lives with publications, not here.
"""

from typing import Optional

from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, DirectoryScope, GroupStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember


def can_read_group_content(member: Optional[FellowshipMember], group: FellowshipGroup) -> bool:
    """Owners/Admins read every Group's history, archived included; others read only their current operating Group."""
    if member is None or member.fellowship_id != group.fellowship_id:
        return False
    if member.role in FELLOWSHIP_MANAGER_ROLES:
        return True
    return group.status == GroupStatus.ACTIVE and member.group_id == group.id


def can_interact_in_group(member: Optional[FellowshipMember], group: FellowshipGroup) -> bool:
    """Publishing, commenting, and prayer actions need an operating Group; an archive is read-only for everyone."""
    return group.status == GroupStatus.ACTIVE and can_read_group_content(member, group)


def directory_scope(member: FellowshipMember) -> DirectoryScope:
    """Owners/Admins read the whole directory; Group Leaders and Members their own Group; Unassigned Members nothing.

    The directory is separate from content and care: it never changes who reads a publication or manages care.
    """
    if member.role in FELLOWSHIP_MANAGER_ROLES:
        return DirectoryScope.FELLOWSHIP
    return DirectoryScope.GROUP if member.group_id is not None else DirectoryScope.NONE


def can_read_group_directory(member: FellowshipMember, group: FellowshipGroup) -> bool:
    """Owners/Admins read every Group's entry, archived included; others only their current operating Group."""
    if member.fellowship_id != group.fellowship_id:
        return False
    if directory_scope(member) == DirectoryScope.FELLOWSHIP:
        return True
    return group.status == GroupStatus.ACTIVE and member.group_id == group.id


def holds_care_authority(member: Optional[FellowshipMember]) -> bool:
    """Owners/Admins, and anyone currently leading a Group, manage someone's care."""
    return member is not None and (member.role in FELLOWSHIP_MANAGER_ROLES or member.is_group_leader)


def can_manage_care(manager: Optional[FellowshipMember], subject: FellowshipMember) -> bool:
    """Owners/Admins manage every other member's care; a Group Leader only the members of the Group they currently lead.

    Nobody manages their own care: their request reaches the other managers instead.
    """
    if not holds_care_authority(manager) or manager.fellowship_id != subject.fellowship_id or manager.user_id == subject.user_id:
        return False
    return manager.role in FELLOWSHIP_MANAGER_ROLES or subject.group_id == manager.group_id
