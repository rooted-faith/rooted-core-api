"""Member care: own requests, manager acknowledgement, tracking, and clear (ROO-141, ROO-194).

A member's request and the managers' tracking are separate records, and no action on one writes the
other. Clearing tracking returns follow-up to none without touching the request. Authority comes
from the current membership on every call (`can_manage_care`), so transfer, departure, removal, and
Group archival change it at once. Mutations lock the Fellowship row first, the lock every membership
change takes, and check everything before writing.
"""

from datetime import UTC, datetime
from typing import Callable, Optional
from uuid import UUID, uuid4

from portal.application.fellowship.commands import UpdateCareTrackingCommand
from portal.application.fellowship.results import CareRecordListResult, CareRecordResult, CareRequestResult, CareTrackingResult, MyCareRequestResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import CareRequestStatus, CareTrackingStatus, FellowshipErrorCode
from portal.domain.fellowship.entities import FellowshipCareRequest, FellowshipCareTracking, FellowshipMember
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.fellowship.policies import can_manage_care, holds_care_authority
from portal.domain.fellowship.ports import (
    FellowshipCareRepositoryPort,
    FellowshipGroupRepositoryPort,
    FellowshipNotificationPublisherPort,
    FellowshipRepositoryPort,
    NullFellowshipNotificationPublisher,
)
from portal.exceptions.responses import BadRequestException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class FellowshipCareService:
    """Members submit/cancel their own request; Owners/Admins (whole Fellowship) and Group Leaders (own Group) acknowledge and track."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        care_repository: FellowshipCareRepositoryPort,
        clock: Optional[Callable[[], datetime]] = None,
        notifications: Optional[FellowshipNotificationPublisherPort] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._care_repository = care_repository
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
        # Lock first so the caller's role and Group are read in the same serialized step as the change.
        if not await self._fellowship_repository.lock_fellowship(fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        return await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)

    async def _require_subject(self, caller: FellowshipMember, user_id: UUID) -> FellowshipMember:
        subject = await self._group_repository.get_member(fellowship_id=caller.fellowship_id, user_id=user_id)
        if subject is None:
            raise NotFoundException(detail="Not a member of this Fellowship", error_code=FellowshipErrorCode.MEMBER_NOT_FOUND.value)
        if not can_manage_care(caller, subject):
            raise ForbiddenException(
                detail="Owners and Admins manage care across the Fellowship, Group Leaders within their own Group",
                error_code=FellowshipErrorCode.PERMISSION_DENIED.value,
            )
        return subject

    # --- Results ---------------------------------------------------------------------------

    @staticmethod
    def _request_result(request: Optional[FellowshipCareRequest]) -> Optional[CareRequestResult]:
        if request is None:
            return None
        return CareRequestResult(
            id=request.id,
            status=request.status,
            requested_at=request.created_at,
            acknowledged_at=request.acknowledged_at,
            acknowledged_by_user_id=request.acknowledged_by_user_id,
        )

    @staticmethod
    def _tracking_result(tracking: Optional[FellowshipCareTracking]) -> Optional[CareTrackingResult]:
        if tracking is None:
            return None
        return CareTrackingResult(
            status=tracking.status,
            identified_at=tracking.created_at,
            identified_by_user_id=tracking.identified_by_user_id,
            updated_at=tracking.status_updated_at,
            updated_by_user_id=tracking.status_updated_by_user_id,
        )

    def _record_result(
        self, subject: FellowshipMember, request: Optional[FellowshipCareRequest], tracking: Optional[FellowshipCareTracking]
    ) -> CareRecordResult:
        return CareRecordResult(
            user_id=subject.user_id,
            display_name=subject.display_name,
            group_id=subject.group_id,
            request=self._request_result(request),
            tracking=self._tracking_result(tracking),
        )

    async def _read_record(self, subject: FellowshipMember) -> CareRecordResult:
        request = await self._care_repository.get_open_request(subject.membership_id)
        tracking = await self._care_repository.get_tracking(subject.membership_id)
        return self._record_result(subject, request, tracking)

    # --- Own request -----------------------------------------------------------------------

    @distributed_trace()
    async def get_my_request(self, *, auth_user_id: UUID, fellowship_id: UUID) -> MyCareRequestResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        return MyCareRequestResult(request=self._request_result(await self._care_repository.get_open_request(caller.membership_id)))

    @distributed_trace()
    async def submit_request(self, *, auth_user_id: UUID, fellowship_id: UUID) -> CareRequestResult:
        """Return the open request, creating it when there is none, so a retried submit never duplicates it."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        request = await self._care_repository.get_open_request(caller.membership_id)
        if request is None:
            request = FellowshipCareRequest(id=uuid4(), membership_id=caller.membership_id, status=CareRequestStatus.OPEN, created_at=self._clock())
            await self._care_repository.insert_request(request.model_dump())
            # Generic by type: the event names who asked only so delivery can find their Group Leaders.
            self._notifications.publish(
                FellowshipNotificationEvent(
                    type=NotificationType.CARE_REQUESTED, fellowship_id=fellowship_id, actor_user_id=caller.user_id, subject_user_id=caller.user_id
                )
            )
        return self._request_result(request)

    @distributed_trace()
    async def cancel_request(self, *, auth_user_id: UUID, fellowship_id: UUID) -> None:
        """Only the member cancels their request; manager tracking is left as it is."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        request = await self._care_repository.get_open_request(caller.membership_id)
        if request is None:
            raise NotFoundException(detail="No open care request", error_code=FellowshipErrorCode.CARE_REQUEST_NOT_FOUND.value)
        await self._care_repository.cancel_request(request_id=request.id, cancelled_at=self._clock())

    # --- Care managers ---------------------------------------------------------------------

    @distributed_trace()
    async def list_records(self, *, auth_user_id: UUID, fellowship_id: UUID) -> CareRecordListResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        if not holds_care_authority(caller):
            raise ForbiddenException(detail="Only Owners, Admins, and Group Leaders read care records", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        request_by_membership = {item.membership_id: item for item in await self._care_repository.list_open_requests(fellowship_id)}
        tracking_by_membership = {item.membership_id: item for item in await self._care_repository.list_tracking(fellowship_id)}
        subjects = [
            member
            for member in await self._group_repository.list_members(fellowship_id)
            if (member.membership_id in request_by_membership or member.membership_id in tracking_by_membership) and can_manage_care(caller, member)
        ]
        subjects.sort(key=lambda member: ((member.display_name or "").casefold(), str(member.user_id)))
        return CareRecordListResult(
            items=[
                self._record_result(member, request_by_membership.get(member.membership_id), tracking_by_membership.get(member.membership_id))
                for member in subjects
            ]
        )

    @distributed_trace()
    async def get_record(self, *, auth_user_id: UUID, fellowship_id: UUID, user_id: UUID) -> CareRecordResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        return await self._read_record(await self._require_subject(caller, user_id))

    @distributed_trace()
    async def acknowledge_request(self, *, auth_user_id: UUID, fellowship_id: UUID, user_id: UUID) -> CareRecordResult:
        """Record who responded and when; the request stays open, and a later acknowledgement keeps the first one."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        subject = await self._require_subject(caller, user_id)
        request = await self._care_repository.get_open_request(subject.membership_id)
        if request is None:
            raise NotFoundException(detail="No open care request", error_code=FellowshipErrorCode.CARE_REQUEST_NOT_FOUND.value)
        if request.acknowledged_at is None:
            await self._care_repository.acknowledge_request(request_id=request.id, acknowledged_at=self._clock(), acknowledged_by_user_id=caller.user_id)
        return await self._read_record(subject)

    @distributed_trace()
    async def update_tracking(self, *, auth_user_id: UUID, command: UpdateCareTrackingCommand) -> CareRecordResult:
        """Identify a need (first write) or move tracking between states; the member's request is never touched."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        subject = await self._require_subject(caller, command.user_id)
        try:
            status = CareTrackingStatus(command.status)
        except ValueError as error:
            raise BadRequestException(detail="Unknown care tracking status", error_code=FellowshipErrorCode.INVALID_CARE_STATUS.value) from error
        tracking = await self._care_repository.get_tracking(subject.membership_id)
        now = self._clock()
        if tracking is None:
            tracking = FellowshipCareTracking(
                id=uuid4(),
                membership_id=subject.membership_id,
                status=status,
                created_at=now,
                identified_by_user_id=caller.user_id,
                status_updated_at=now,
                status_updated_by_user_id=caller.user_id,
            )
            await self._care_repository.insert_tracking(tracking.model_dump())
        elif tracking.status != status:
            await self._care_repository.update_tracking(tracking_id=tracking.id, status=status, updated_at=now, updated_by_user_id=caller.user_id)
        return await self._read_record(subject)

    @distributed_trace()
    async def clear_tracking(self, *, auth_user_id: UUID, fellowship_id: UUID, user_id: UUID) -> CareRecordResult:
        """Return follow-up to none. The member's request and acknowledgement stay as they are; no notification."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        subject = await self._require_subject(caller, user_id)
        tracking = await self._care_repository.get_tracking(subject.membership_id)
        if tracking is not None:
            await self._care_repository.clear_tracking(tracking_id=tracking.id)
        return await self._read_record(subject)
