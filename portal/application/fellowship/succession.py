"""Responsibility-succession guard shared by role changes, transfer, departure, and removal."""

from typing import Optional
from uuid import UUID

from portal.domain.fellowship.constants import FellowshipErrorCode, FellowshipRole, GroupStatus, leads_group
from portal.domain.fellowship.entities import FellowshipMember
from portal.domain.fellowship.ports import FellowshipGroupRepositoryPort
from portal.exceptions.responses import ConflictErrorException


async def refuse_losing_last_group_leader(
    group_repository: FellowshipGroupRepositoryPort, member: FellowshipMember, *, role: FellowshipRole, group_id: Optional[UUID]
) -> None:
    """Refuse a role change or transfer, to `role` in `group_id`, that leaves the member's operating Group with no Group Leader."""
    if member.is_group_leader and not (group_id == member.group_id and leads_group(role, group_id)):
        await _refuse_if_last_leader(group_repository, member)


async def refuse_ending_last_group_leader(group_repository: FellowshipGroupRepositoryPort, member: FellowshipMember) -> None:
    """Refuse a departure or removal that leaves the member's operating Group with no Group Leader."""
    if member.is_group_leader:
        await _refuse_if_last_leader(group_repository, member)


async def _refuse_if_last_leader(group_repository: FellowshipGroupRepositoryPort, member: FellowshipMember) -> None:
    # An archived Group has nobody to lead; account deletion is a separate exception (ROO-148).
    group = await group_repository.get_group(fellowship_id=member.fellowship_id, group_id=member.group_id)
    if group is not None and group.status == GroupStatus.ACTIVE and await group_repository.count_group_leaders(member.group_id) <= 1:
        raise ConflictErrorException(detail="Appoint another Group Leader before removing the last one", error_code=FellowshipErrorCode.LAST_GROUP_LEADER.value)
