"""Administer Groups, Group affiliation, Fellowship roles, and ownership handover (ROO-127, ROO-129)."""

from datetime import UTC, datetime
from typing import Callable, Optional
from uuid import UUID, uuid4

from portal.application.fellowship.commands import (
    AssignGroupMemberCommand,
    ChangeMemberRoleCommand,
    CreateGroupCommand,
    MemberFilter,
    TransferGroupMemberCommand,
    TransferOwnershipCommand,
)
from portal.application.fellowship.results import (
    GroupDetailResult,
    GroupLeaderResult,
    GroupListResult,
    GroupResult,
    MemberListResult,
    MemberResult,
    OwnershipTransferResult,
)
from portal.application.fellowship.succession import refuse_losing_last_group_leader
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import (
    DEFAULT_FELLOWSHIP_MAX_GROUP_MEMBERS,
    FELLOWSHIP_MANAGER_ROLES,
    DirectoryScope,
    FellowshipErrorCode,
    FellowshipRole,
    GroupStatus,
)
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.fellowship.policies import can_read_group_directory, directory_scope
from portal.domain.fellowship.ports import (
    FellowshipCapacitySettingsPort,
    FellowshipGroupRepositoryPort,
    FellowshipNotificationPublisherPort,
    FellowshipRepositoryPort,
    NullFellowshipNotificationPublisher,
)
from portal.exceptions.responses import BadRequestException, ConflictErrorException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace

_ASSIGNABLE_ROLES = frozenset({FellowshipRole.ADMIN, FellowshipRole.GROUP_LEADER, FellowshipRole.MEMBER})


class FellowshipGroupService:
    """Member/Group directory scoped to each member (ROO-190); Group and role mutations for Owners and Admins.

    Every mutation locks the Fellowship row first (the same lock admission takes) and checks
    everything before writing. Refused requests still commit, so they must leave no partial writes.
    """

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        capacity_settings: FellowshipCapacitySettingsPort,
        clock: Optional[Callable[[], datetime]] = None,
        notifications: Optional[FellowshipNotificationPublisherPort] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._capacity_settings = capacity_settings
        self._clock = clock or (lambda: datetime.now(UTC))
        self._notifications = notifications or NullFellowshipNotificationPublisher()

    # --- Access ----------------------------------------------------------------------------

    async def _require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        caller = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=end_user.id)
        if caller is None or await self._fellowship_repository.get_by_id(fellowship_id) is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        return caller

    async def _lock_and_require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        # Lock first so the caller's role is read in the same serialized step as the change.
        if not await self._fellowship_repository.lock_fellowship(fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        return await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)

    @staticmethod
    def _require_manager_role(caller: FellowshipMember) -> None:
        if caller.role not in FELLOWSHIP_MANAGER_ROLES:
            raise ForbiddenException(detail="Only Owners and Admins administer Groups", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)

    async def _lock_and_require_manager(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        self._require_manager_role(caller)
        return caller

    async def _require_target(self, *, fellowship_id: UUID, user_id: UUID) -> FellowshipMember:
        target = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=user_id)
        if target is None:
            raise NotFoundException(detail="Not a member of this Fellowship", error_code=FellowshipErrorCode.MEMBER_NOT_FOUND.value)
        return target

    async def _require_group(self, *, fellowship_id: UUID, group_id: UUID) -> FellowshipGroup:
        group = await self._group_repository.get_group(fellowship_id=fellowship_id, group_id=group_id)
        if group is None:
            raise NotFoundException(detail="Group not found", error_code=FellowshipErrorCode.GROUP_NOT_FOUND.value)
        return group

    async def _max_group_members(self) -> int:
        value = await self._capacity_settings.get_max_group_members()
        return value if value > 0 else DEFAULT_FELLOWSHIP_MAX_GROUP_MEMBERS

    def _notify_member(self, notification_type: NotificationType, *, actor: FellowshipMember, target: FellowshipMember) -> None:
        """Tell the affected member their Group or role changed. Callers publish only after a real change, so a repeat sends nothing."""
        self._notifications.publish(
            FellowshipNotificationEvent(type=notification_type, fellowship_id=target.fellowship_id, actor_user_id=actor.user_id, subject_user_id=target.user_id)
        )

    # --- Results ---------------------------------------------------------------------------

    @staticmethod
    def _member_result(member: FellowshipMember, group_names: dict[UUID, str]) -> MemberResult:
        return MemberResult(
            user_id=member.user_id,
            display_name=member.display_name,
            role=member.role,
            group_id=member.group_id,
            group_name=group_names.get(member.group_id) if member.group_id is not None else None,
            is_group_leader=member.is_group_leader,
            joined_at=member.joined_at,
        )

    @staticmethod
    def _group_result(group: FellowshipGroup, members: list[FellowshipMember], max_members: int) -> GroupResult:
        in_group = [member for member in members if member.group_id == group.id]
        leaders = [GroupLeaderResult(user_id=member.user_id, display_name=member.display_name) for member in in_group if member.is_group_leader]
        return GroupResult(
            id=group.id,
            fellowship_id=group.fellowship_id,
            name=group.name,
            status=group.status,
            member_count=len(in_group),
            max_members=max_members,
            leaders=leaders,
            awaiting_group_leader=group.status == GroupStatus.ACTIVE and not leaders,
            created_at=group.created_at,
        )

    async def _group_detail(self, group: FellowshipGroup) -> GroupDetailResult:
        members = await self._group_repository.list_members(group.fellowship_id)
        summary = self._group_result(group, members, await self._max_group_members())
        group_names = {group.id: group.name}
        return GroupDetailResult(
            **summary.model_dump(), members=[self._member_result(member, group_names) for member in _sorted_members(members) if member.group_id == group.id]
        )

    async def _read_member(self, *, fellowship_id: UUID, user_id: UUID) -> MemberResult:
        member = await self._require_target(fellowship_id=fellowship_id, user_id=user_id)
        group_names = {}
        if member.group_id is not None:
            group = await self._require_group(fellowship_id=fellowship_id, group_id=member.group_id)
            group_names[group.id] = group.name
        return self._member_result(member, group_names)

    # --- Reads -----------------------------------------------------------------------------

    @staticmethod
    def _parse_role_filter(value: Optional[str]) -> Optional[FellowshipRole]:
        if value is None:
            return None
        try:
            return FellowshipRole(value)
        except ValueError as exc:
            raise BadRequestException(detail="role must be owner, admin, group_leader, or member", error_code=FellowshipErrorCode.INVALID_ROLE.value) from exc

    @staticmethod
    def _matches(member: FellowshipMember, *, member_filter: MemberFilter, role: Optional[FellowshipRole]) -> bool:
        if member_filter.name and member_filter.name.casefold() not in (member.display_name or "").casefold():
            return False
        if role == FellowshipRole.GROUP_LEADER:
            # Group Leader responsibility includes Owners and Admins who lead a Group.
            if not member.is_group_leader:
                return False
        elif role is not None and member.role != role:
            return False
        if member_filter.group_id is not None and member.group_id != member_filter.group_id:
            return False
        if member_filter.unassigned is not None and (member.group_id is None) != member_filter.unassigned:
            return False
        return True

    async def _read_directory(self, caller: FellowshipMember) -> tuple[list[FellowshipGroup], list[FellowshipMember]]:
        """The Groups and members the caller may read. Filters apply afterwards, so they only ever narrow this."""
        groups = [group for group in await self._group_repository.list_groups(caller.fellowship_id) if can_read_group_directory(caller, group)]
        members = await self._group_repository.list_members(caller.fellowship_id)
        if directory_scope(caller) != DirectoryScope.FELLOWSHIP:
            readable_group_ids = {group.id for group in groups}
            members = [member for member in members if member.group_id in readable_group_ids]
        return groups, members

    @distributed_trace()
    async def list_members(self, *, auth_user_id: UUID, fellowship_id: UUID, member_filter: MemberFilter) -> MemberListResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        role = self._parse_role_filter(member_filter.role)
        groups, members = await self._read_directory(caller)
        group_names = {group.id: group.name for group in groups}
        return MemberListResult(
            items=[
                self._member_result(member, group_names) for member in _sorted_members(members) if self._matches(member, member_filter=member_filter, role=role)
            ],
            visible_scope=directory_scope(caller),
        )

    @staticmethod
    def _parse_group_status(value: Optional[str]) -> Optional[GroupStatus]:
        if value is None or value == "all":
            return None
        try:
            return GroupStatus(value)
        except ValueError as exc:
            raise BadRequestException(detail="status must be active, archived, or all", error_code=FellowshipErrorCode.INVALID_GROUP_STATUS.value) from exc

    @distributed_trace()
    async def list_groups(self, *, auth_user_id: UUID, fellowship_id: UUID, name: Optional[str], status: Optional[str]) -> GroupListResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        parsed_status = self._parse_group_status(status)
        groups, members = await self._read_directory(caller)
        max_members = await self._max_group_members()
        return GroupListResult(
            items=[
                self._group_result(group, members, max_members)
                for group in groups
                if (parsed_status is None or group.status == parsed_status) and (not name or name.casefold() in group.name.casefold())
            ],
            visible_scope=directory_scope(caller),
        )

    @distributed_trace()
    async def get_group(self, *, auth_user_id: UUID, fellowship_id: UUID, group_id: UUID) -> GroupDetailResult:
        """An unknown id is 404 for everyone; a Group outside the caller's directory is 403, which reveals only that it exists."""
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        group = await self._require_group(fellowship_id=fellowship_id, group_id=group_id)
        if not can_read_group_directory(caller, group):
            raise ForbiddenException(detail="This Group is outside your directory", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        return await self._group_detail(group)

    # --- Group mutations -------------------------------------------------------------------

    @distributed_trace()
    async def create_group(self, *, auth_user_id: UUID, command: CreateGroupCommand) -> GroupDetailResult:
        """Create a Group with its first Group Leader, so no operating Group starts without one."""
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        leader = await self._require_target(fellowship_id=command.fellowship_id, user_id=command.leader_user_id)
        if leader.group_id is not None:
            raise ConflictErrorException(detail="This person already belongs to a Group", error_code=FellowshipErrorCode.MEMBER_ALREADY_GROUPED.value)
        group = FellowshipGroup(id=uuid4(), fellowship_id=command.fellowship_id, name=command.name.strip(), created_at=self._clock())
        await self._group_repository.insert_group(group.model_dump(exclude={"archived_at"}))
        leader_role = FellowshipRole.GROUP_LEADER if leader.role == FellowshipRole.MEMBER else leader.role
        await self._group_repository.update_member(membership_id=leader.membership_id, role=leader_role, group_id=group.id)
        self._notify_member(
            NotificationType.MEMBER_ROLE_CHANGED if leader_role != leader.role else NotificationType.MEMBER_GROUP_CHANGED, actor=caller, target=leader
        )
        return await self._group_detail(group)

    @distributed_trace()
    async def assign_member(self, *, auth_user_id: UUID, command: AssignGroupMemberCommand) -> MemberResult:
        """Place an Unassigned Member in a Group. Moving someone already in a Group is `transfer_member`."""
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        group = await self._require_group(fellowship_id=command.fellowship_id, group_id=command.group_id)
        target = await self._require_target(fellowship_id=command.fellowship_id, user_id=command.user_id)
        if target.group_id == group.id:
            return await self._read_member(fellowship_id=command.fellowship_id, user_id=target.user_id)
        self._refuse_archived(group)
        if target.group_id is not None:
            raise ConflictErrorException(detail="This person already belongs to a Group", error_code=FellowshipErrorCode.MEMBER_ALREADY_GROUPED.value)
        await self._refuse_when_group_full(group)
        await self._group_repository.update_member(membership_id=target.membership_id, role=target.role, group_id=group.id)
        self._notify_member(NotificationType.MEMBER_GROUP_CHANGED, actor=caller, target=target)
        return await self._read_member(fellowship_id=command.fellowship_id, user_id=target.user_id)

    @staticmethod
    def _refuse_archived(group: FellowshipGroup) -> None:
        if group.status == GroupStatus.ARCHIVED:
            raise ConflictErrorException(detail="Archived Groups accept no new members", error_code=FellowshipErrorCode.GROUP_ARCHIVED.value)

    async def _refuse_when_group_full(self, group: FellowshipGroup) -> None:
        if await self._group_repository.count_group_members(group.id) >= await self._max_group_members():
            raise ConflictErrorException(detail="Group is at capacity", error_code=FellowshipErrorCode.GROUP_FULL.value)

    @distributed_trace()
    async def transfer_member(self, *, auth_user_id: UUID, command: TransferGroupMemberCommand) -> MemberResult:
        """Move a member to another Group, or out of their Group when `group_id` is None.

        Publications stay with the Group they were addressed to. A `group_leader` arrives as a `member`:
        leading the new Group is a separate appointment. Owners/Admins keep their role and lead the Group they join.
        """
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        target = await self._require_target(fellowship_id=command.fellowship_id, user_id=command.user_id)
        group = None if command.group_id is None else await self._require_group(fellowship_id=command.fellowship_id, group_id=command.group_id)
        if target.group_id == command.group_id:
            return await self._read_member(fellowship_id=command.fellowship_id, user_id=target.user_id)
        if group is not None:
            self._refuse_archived(group)
            await self._refuse_when_group_full(group)
        new_role = FellowshipRole.MEMBER if target.role == FellowshipRole.GROUP_LEADER else target.role
        await refuse_losing_last_group_leader(self._group_repository, target, role=new_role, group_id=command.group_id)
        await self._group_repository.update_member(membership_id=target.membership_id, role=new_role, group_id=command.group_id)
        self._notify_member(NotificationType.MEMBER_GROUP_CHANGED, actor=caller, target=target)
        return await self._read_member(fellowship_id=command.fellowship_id, user_id=target.user_id)

    @distributed_trace()
    async def archive_group(self, *, auth_user_id: UUID, fellowship_id: UUID, group_id: UUID) -> GroupDetailResult:
        """Retire a Group after reorganization. Its identity and publications stay; everyone still in it becomes Unassigned.

        Archiving is the authorized way an operating Group stops needing a Group Leader. Archiving again changes nothing.
        """
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        group = await self._require_group(fellowship_id=fellowship_id, group_id=group_id)
        if group.status == GroupStatus.ACTIVE:
            released = [member for member in await self._group_repository.list_members(fellowship_id) if member.group_id == group.id]
            archived_at = self._clock()
            await self._group_repository.archive_group(group_id=group.id, archived_at=archived_at)
            await self._group_repository.release_group_members(group.id)
            group = group.model_copy(update={"archived_at": archived_at})
            for member in released:
                self._notify_member(NotificationType.MEMBER_GROUP_CHANGED, actor=caller, target=member)
        return await self._group_detail(group)

    # --- Roles -----------------------------------------------------------------------------

    @staticmethod
    def _parse_assignable_role(value: str) -> FellowshipRole:
        try:
            role = FellowshipRole(value)
        except ValueError:
            role = None
        if role not in _ASSIGNABLE_ROLES:
            raise BadRequestException(
                detail="role must be admin, group_leader, or member; ownership moves only through transfer", error_code=FellowshipErrorCode.INVALID_ROLE.value
            )
        return role

    @distributed_trace()
    async def change_role(self, *, auth_user_id: UUID, command: ChangeMemberRoleCommand) -> MemberResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        new_role = self._parse_assignable_role(command.role)
        if caller.user_id == command.user_id:
            raise ForbiddenException(detail="Nobody changes their own role", error_code=FellowshipErrorCode.SELF_ROLE_CHANGE.value)
        self._require_manager_role(caller)
        target = await self._require_target(fellowship_id=command.fellowship_id, user_id=command.user_id)
        if target.role == FellowshipRole.OWNER:
            raise ConflictErrorException(detail="The Owner changes only through ownership transfer", error_code=FellowshipErrorCode.SOLE_OWNER.value)
        if FellowshipRole.ADMIN in (new_role, target.role) and caller.role != FellowshipRole.OWNER:
            raise ForbiddenException(detail="Only the Owner appoints or removes Admins", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        if new_role != target.role:
            if new_role == FellowshipRole.GROUP_LEADER and target.group_id is None:
                raise ConflictErrorException(detail="A Group Leader must belong to a Group", error_code=FellowshipErrorCode.GROUP_REQUIRED.value)
            await refuse_losing_last_group_leader(self._group_repository, target, role=new_role, group_id=target.group_id)
            await self._group_repository.update_member(membership_id=target.membership_id, role=new_role, group_id=target.group_id)
            self._notify_member(NotificationType.MEMBER_ROLE_CHANGED, actor=caller, target=target)
        return await self._read_member(fellowship_id=command.fellowship_id, user_id=target.user_id)

    @distributed_trace()
    async def transfer_ownership(self, *, auth_user_id: UUID, command: TransferOwnershipCommand) -> OwnershipTransferResult:
        """The accepted handover path for the sole Owner. Group affiliations stay as they are."""
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        if caller.role != FellowshipRole.OWNER:
            raise ForbiddenException(detail="Only the Owner transfers ownership", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        if caller.user_id == command.new_owner_user_id:
            raise ForbiddenException(detail="Choose another member as the new Owner", error_code=FellowshipErrorCode.SELF_ROLE_CHANGE.value)
        successor = await self._require_target(fellowship_id=command.fellowship_id, user_id=command.new_owner_user_id)
        # Demote first: at most one active Owner may exist at any moment (uq_membership_one_owner).
        await self._group_repository.update_member(membership_id=caller.membership_id, role=FellowshipRole.ADMIN, group_id=caller.group_id)
        await self._group_repository.update_member(membership_id=successor.membership_id, role=FellowshipRole.OWNER, group_id=successor.group_id)
        self._notify_member(NotificationType.MEMBER_ROLE_CHANGED, actor=caller, target=successor)
        return OwnershipTransferResult(
            previous_owner=await self._read_member(fellowship_id=command.fellowship_id, user_id=caller.user_id),
            owner=await self._read_member(fellowship_id=command.fellowship_id, user_id=successor.user_id),
        )


_ROLE_ORDER = {FellowshipRole.OWNER: 0, FellowshipRole.ADMIN: 1, FellowshipRole.GROUP_LEADER: 2, FellowshipRole.MEMBER: 3}


def _sorted_members(members: list[FellowshipMember]) -> list[FellowshipMember]:
    """Owner, Admins, Group Leaders, then Members; by display name, then join time."""
    return sorted(members, key=lambda member: (_ROLE_ORDER[member.role], (member.display_name or "").casefold(), member.joined_at, str(member.user_id)))
