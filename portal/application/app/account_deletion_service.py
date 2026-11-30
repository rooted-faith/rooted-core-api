"""End-user account deletion with Fellowship retention and handover rules (ROO-148).

Personal contributions and private data go; Announcements and Gatherings stay with their audiences and
no author. Unlike the recoverable soft delete of an Admin User, this deletes rows and cannot be undone.
"""

from typing import Optional
from uuid import UUID

from portal.application.app.results import AccountDeletionImpactResult
from portal.domain.app.constants import AccountErrorCode
from portal.domain.app.entities import EndUser, GroupAwaitingLeader
from portal.domain.app.ports import AccountDeletionRepositoryPort, EndUserRepositoryPort
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.fellowship.ports import FellowshipNotificationPublisherPort, FellowshipRepositoryPort, NullFellowshipNotificationPublisher
from portal.exceptions.responses import ConflictErrorException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class AccountDeletionService:
    """Explain and perform the deletion of the caller's own End-user account."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        deletion_repository: AccountDeletionRepositoryPort,
        notifications: Optional[FellowshipNotificationPublisherPort] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._deletion_repository = deletion_repository
        self._notifications = notifications or NullFellowshipNotificationPublisher()

    async def _require_end_user(self, auth_user_id: UUID) -> EndUser:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user

    @distributed_trace()
    async def get_deletion_impact(self, *, auth_user_id: UUID) -> AccountDeletionImpactResult:
        end_user = await self._require_end_user(auth_user_id)
        owned = await self._deletion_repository.list_owned_fellowships(end_user.id)
        return AccountDeletionImpactResult(
            can_delete=not owned,
            owned_fellowships=owned,
            groups_awaiting_leader=await self._deletion_repository.list_groups_awaiting_leader(end_user.id),
            contributions=await self._deletion_repository.count_contributions(end_user.id),
        )

    @distributed_trace()
    async def delete_account(self, *, auth_user_id: UUID, session_family_id: Optional[UUID] = None) -> list[GroupAwaitingLeader]:
        """Delete the caller's End user in one transaction, or refuse before writing anything.

        Being the last Group Leader does not block deletion: the Group stays operating and becomes
        Awaiting Group Leader, and its Owners/Admins are notified after the commit (ROO-150).
        A credential that is also an Admin User identity is kept; only the App session that asked
        for deletion is revoked on it.
        """
        end_user = await self._require_end_user(auth_user_id)
        # Fellowships first, in ascending order, the order publishing and admission take them in, so nothing deadlocks.
        for fellowship_id in sorted(await self._deletion_repository.list_fellowship_ids(end_user.id)):
            await self._fellowship_repository.lock_fellowship(fellowship_id)
        # Then the End user row: a membership written for them from now on (a Fellowship they are creating) waits for this
        # transaction, and one committed before it is seen by the owner check below.
        await self._deletion_repository.lock_end_user(end_user.id)
        if await self._deletion_repository.list_owned_fellowships(end_user.id):
            raise ConflictErrorException(
                detail="Transfer ownership or dissolve each owned Fellowship first", error_code=AccountErrorCode.OWNS_FELLOWSHIPS.value
            )
        awaiting_leader = await self._deletion_repository.list_groups_awaiting_leader(end_user.id)
        await self._deletion_repository.delete_personal_publications(end_user.id)
        await self._deletion_repository.delete_end_user(end_user.id)
        if not await self._deletion_repository.is_platform_admin(auth_user_id):
            await self._deletion_repository.delete_credential(auth_user_id)
        elif session_family_id is not None:
            await self._deletion_repository.revoke_session_family(auth_user_id=auth_user_id, family_id=session_family_id)
        for group in awaiting_leader:
            self._notifications.publish(
                FellowshipNotificationEvent(
                    type=NotificationType.GROUP_AWAITING_LEADER, fellowship_id=group.fellowship_id, actor_user_id=end_user.id, group_id=group.group_id
                )
            )
        return awaiting_leader
