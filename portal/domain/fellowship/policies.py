"""Group access rules shared by Group administration and content authorization.

A person reaches a Group only through a current membership: departure and removal end every
internal-content path. The author's own-publication exception after a transfer is a content rule
and lives with publications, not here.
"""

from typing import Optional

from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, GroupStatus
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
