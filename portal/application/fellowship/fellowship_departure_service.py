"""Leave, remove, lift reentry restrictions, and dissolve Fellowships (ROO-129).

Every mutation locks the Fellowship row first, the lock admission and Group administration take, and
checks everything before writing: refused requests still commit, so they must leave no partial writes.
"""

from datetime import UTC, datetime
from typing import Callable, Optional
from uuid import UUID, uuid4

from portal.application.fellowship.results import ReentryRestrictionListResult, ReentryRestrictionResult
from portal.application.fellowship.succession import refuse_ending_last_group_leader
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, FellowshipErrorCode, FellowshipRole, MembershipEndReason
from portal.domain.fellowship.entities import FellowshipMember, FellowshipReentryRestriction
from portal.domain.fellowship.ports import (
    FellowshipAdmissionRepositoryPort,
    FellowshipGroupRepositoryPort,
    FellowshipRepositoryPort,
    PrimaryFellowshipStorePort,
)
from portal.exceptions.responses import ConflictErrorException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class FellowshipDepartureService:
    """How memberships end: voluntary departure, administrative removal, and Owner-authorized dissolution."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        admission_repository: FellowshipAdmissionRepositoryPort,
        primary_fellowship_store: PrimaryFellowshipStorePort,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._admission_repository = admission_repository
        self._primary_fellowship_store = primary_fellowship_store
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _lock_and_require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        # Lock first so the caller's role is read in the same serialized step as the change.
        if not await self._fellowship_repository.lock_fellowship(fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        caller = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=end_user.id)
        if caller is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        return caller

    async def _lock_and_require_manager(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        if caller.role not in FELLOWSHIP_MANAGER_ROLES:
            raise ForbiddenException(detail="Only Owners and Admins remove members", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        return caller

    async def _end(self, member: FellowshipMember, reason: MembershipEndReason) -> None:
        """End one membership after the sole-Owner and last-Group-Leader guards; a departed Fellowship is never Primary."""
        if member.role == FellowshipRole.OWNER:
            raise ConflictErrorException(detail="Transfer ownership or dissolve the Fellowship first", error_code=FellowshipErrorCode.SOLE_OWNER.value)
        await refuse_ending_last_group_leader(self._group_repository, member)
        await self._fellowship_repository.end_membership(membership_id=member.membership_id, reason=reason)
        await self._primary_fellowship_store.clear_primary_fellowship(fellowship_id=member.fellowship_id, user_id=member.user_id)

    @distributed_trace()
    async def leave_fellowship(self, *, auth_user_id: UUID, fellowship_id: UUID) -> None:
        """Voluntary departure: no reentry restriction, so a valid invitation readmits the person as an Unassigned Member."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        await self._end(caller, MembershipEndReason.LEFT)

    @distributed_trace()
    async def remove_member(self, *, auth_user_id: UUID, fellowship_id: UUID, user_id: UUID) -> None:
        """Administrative removal: blocks invitation-based reentry until an Owner or Admin lifts it."""
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        if caller.user_id == user_id:
            raise ForbiddenException(detail="Leave the Fellowship instead of removing yourself", error_code=FellowshipErrorCode.SELF_REMOVAL.value)
        target = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=user_id)
        if target is None:
            raise NotFoundException(detail="Not a member of this Fellowship", error_code=FellowshipErrorCode.MEMBER_NOT_FOUND.value)
        if target.role == FellowshipRole.ADMIN and caller.role != FellowshipRole.OWNER:
            raise ForbiddenException(detail="Only the Owner removes Admins", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._end(target, MembershipEndReason.REMOVED)
        restriction = FellowshipReentryRestriction(
            id=uuid4(), fellowship_id=fellowship_id, user_id=user_id, restricted_by_user_id=caller.user_id, created_at=self._clock()
        )
        await self._admission_repository.insert_reentry_restriction(restriction.model_dump(exclude={"display_name"}))

    @distributed_trace()
    async def list_reentry_restrictions(self, *, auth_user_id: UUID, fellowship_id: UUID) -> ReentryRestrictionListResult:
        await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        restrictions = await self._admission_repository.list_reentry_restrictions(fellowship_id)
        return ReentryRestrictionListResult(
            items=[
                ReentryRestrictionResult(
                    user_id=item.user_id, display_name=item.display_name, restricted_at=item.created_at, restricted_by_user_id=item.restricted_by_user_id
                )
                for item in restrictions
            ]
        )

    @distributed_trace()
    async def lift_reentry_restriction(self, *, auth_user_id: UUID, fellowship_id: UUID, user_id: UUID) -> None:
        """Lifting does not readmit anyone; the person rejoins through a valid invitation and starts Unassigned."""
        caller = await self._lock_and_require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        lifted = await self._admission_repository.lift_reentry_restriction(
            fellowship_id=fellowship_id, user_id=user_id, lifted_at=self._clock(), lifted_by_user_id=caller.user_id
        )
        if not lifted:
            raise NotFoundException(detail="No active reentry restriction", error_code=FellowshipErrorCode.REENTRY_RESTRICTION_NOT_FOUND.value)

    @distributed_trace()
    async def dissolve_fellowship(self, *, auth_user_id: UUID, fellowship_id: UUID) -> None:
        """Owner-authorized dissolution: every membership ends and invitations stop resolving."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        if caller.role != FellowshipRole.OWNER:
            raise ForbiddenException(detail="Only the Owner dissolves the Fellowship", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._admission_repository.cancel_pending_applications(fellowship_id=fellowship_id, decided_at=self._clock())
        await self._primary_fellowship_store.clear_primary_fellowship(fellowship_id=fellowship_id)
        await self._fellowship_repository.dissolve_fellowship(fellowship_id)
