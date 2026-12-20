"""Admit End users into Fellowships through expiring invitations and approval (ROO-125)."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Callable, Optional
from uuid import UUID, uuid4

from asyncpg import UniqueViolationError

from portal.application.fellowship.commands import IssueInvitationCommand, JoinByInvitationCommand
from portal.application.fellowship.fellowship_service import read_fellowship_capacity
from portal.application.fellowship.results import (
    AdmissionResult,
    ApplicationListResult,
    ApplicationResult,
    FellowshipResult,
    InvitationCreatorResult,
    InvitationListResult,
    InvitationPreviewResult,
    InvitationResult,
    MyApplicationListResult,
    MyApplicationResult,
    MyFellowshipStatusResult,
)
from portal.application.fellowship.review_isolation import check_applicant, require_review_boundary
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import (
    DEFAULT_FELLOWSHIP_MAX_ACTIVE_MEMBERS,
    FELLOWSHIP_MANAGER_ROLES,
    INVITATION_NAME_MAX_LENGTH,
    INVITATION_VALIDITY_DAYS,
    AdmissionOutcome,
    ApplicationStatus,
    FellowshipErrorCode,
    FellowshipRole,
    InvitationAdmissionPolicy,
    InvitationStatus,
    InvitationValidity,
    InvitationViewerState,
)
from portal.domain.fellowship.entities import FellowshipApplication, FellowshipApplicationSummary, FellowshipInvitation, FellowshipMembership
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.fellowship.ports import (
    FellowshipAdmissionRepositoryPort,
    FellowshipCapacitySettingsPort,
    FellowshipNotificationPublisherPort,
    FellowshipRepositoryPort,
    NullFellowshipNotificationPublisher,
)
from portal.exceptions.responses import (
    ApiBaseException,
    BadRequestException,
    ConflictErrorException,
    ForbiddenException,
    GoneException,
    NotFoundException,
    UnauthorizedException,
)
from portal.libs.decorators.sentry_tracer import distributed_trace


def _new_token() -> str:
    return secrets.token_urlsafe(24)


class FellowshipAdmissionService:
    """Invitations, admission applications, and capacity-gated admission."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        admission_repository: FellowshipAdmissionRepositoryPort,
        capacity_settings: FellowshipCapacitySettingsPort,
        clock: Optional[Callable[[], datetime]] = None,
        token_factory: Optional[Callable[[], str]] = None,
        notifications: Optional[FellowshipNotificationPublisherPort] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._admission_repository = admission_repository
        self._capacity_settings = capacity_settings
        self._clock = clock or (lambda: datetime.now(UTC))
        self._token_factory = token_factory or _new_token
        self._notifications = notifications or NullFellowshipNotificationPublisher()

    async def _require_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    async def _require_manager(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMembership:
        user_id = await self._require_end_user_id(auth_user_id)
        membership = await self._fellowship_repository.get_membership(fellowship_id=fellowship_id, user_id=user_id)
        if membership is None or await self._fellowship_repository.get_by_id(fellowship_id) is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        if membership.role not in FELLOWSHIP_MANAGER_ROLES:
            raise ForbiddenException(detail="Only Owners and Admins manage admission", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        return membership

    @staticmethod
    def _parse_policy(value: str) -> InvitationAdmissionPolicy:
        try:
            return InvitationAdmissionPolicy(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="admission_policy must be direct or approval", error_code=FellowshipErrorCode.INVALID_ADMISSION_POLICY.value
            ) from exc

    @staticmethod
    def _parse_validity(value: str) -> InvitationValidity:
        try:
            return InvitationValidity(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="validity must be 7d, 30d, or permanent", error_code=FellowshipErrorCode.INVALID_INVITATION_VALIDITY.value
            ) from exc

    @staticmethod
    def _normalize_name(value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped or len(stripped) > INVITATION_NAME_MAX_LENGTH:
            raise ApiBaseException(status_code=422, detail="name must be 1–40 characters after trimming")
        return stripped

    def _invitation_result(self, invitation: FellowshipInvitation) -> InvitationResult:
        return InvitationResult(
            id=invitation.id,
            fellowship_id=invitation.fellowship_id,
            name=invitation.name,
            token=invitation.token,
            admission_policy=invitation.admission_policy,
            validity=invitation.validity,
            status=invitation.status_at(self._clock()),
            expires_at=invitation.expires_at,
            revoked_at=invitation.revoked_at,
            created_at=invitation.created_at,
            creator=InvitationCreatorResult(user_id=invitation.created_by_user_id, display_name=invitation.creator_display_name),
            usage_count=invitation.usage_count,
        )

    @distributed_trace()
    async def issue_invitation(self, *, auth_user_id: UUID, command: IssueInvitationCommand) -> InvitationResult:
        manager = await self._require_manager(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        policy = self._parse_policy(command.admission_policy)
        validity = self._parse_validity(command.validity)
        name = self._normalize_name(command.name)
        now = self._clock()
        days = INVITATION_VALIDITY_DAYS[validity]
        if validity == InvitationValidity.PERMANENT:
            await self._lock_fellowship(command.fellowship_id)
            existing = await self._admission_repository.get_active_permanent_invitation(fellowship_id=command.fellowship_id, admission_policy=policy)
            if existing is not None:
                raise ConflictErrorException(
                    detail="An active permanent invitation already exists for this admission policy",
                    error_code=FellowshipErrorCode.PERMANENT_INVITATION_EXISTS.value,
                )
        invitation_id = uuid4()
        invitation = FellowshipInvitation(
            id=invitation_id,
            fellowship_id=command.fellowship_id,
            name=name,
            token=self._token_factory(),
            admission_policy=policy,
            validity=validity,
            expires_at=None if days is None else now + timedelta(days=days),
            created_at=now,
            created_by_user_id=manager.user_id,
            usage_count=0,
        )
        try:
            await self._admission_repository.insert_invitation(invitation.model_dump(exclude={"revoked_at", "creator_display_name"}))
        except UniqueViolationError as error:
            if validity == InvitationValidity.PERMANENT:
                raise ConflictErrorException(
                    detail="An active permanent invitation already exists for this admission policy",
                    error_code=FellowshipErrorCode.PERMANENT_INVITATION_EXISTS.value,
                ) from error
            raise
        stored = await self._admission_repository.get_invitation(fellowship_id=command.fellowship_id, invitation_id=invitation_id)
        return self._invitation_result(stored)

    @distributed_trace()
    async def list_invitations(self, *, auth_user_id: UUID, fellowship_id: UUID) -> InvitationListResult:
        await self._require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        invitations = await self._admission_repository.list_active_invitations(fellowship_id, now=self._clock())
        return InvitationListResult(items=[self._invitation_result(item) for item in invitations])

    @distributed_trace()
    async def revoke_invitation(self, *, auth_user_id: UUID, fellowship_id: UUID, invitation_id: UUID) -> InvitationResult:
        """Idempotent: revoking an already revoked invitation keeps its original revocation time."""
        manager = await self._require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        invitation = await self._admission_repository.get_invitation(fellowship_id=fellowship_id, invitation_id=invitation_id)
        if invitation is None:
            raise NotFoundException(detail="Invitation not found", error_code=FellowshipErrorCode.INVITATION_NOT_FOUND.value)
        if invitation.revoked_at is None:
            await self._admission_repository.revoke_invitation(invitation_id=invitation.id, revoked_at=self._clock(), revoked_by_user_id=manager.user_id)
            invitation = await self._admission_repository.get_invitation(fellowship_id=fellowship_id, invitation_id=invitation_id)
        return self._invitation_result(invitation)

    async def _require_usable_invitation(self, token: str) -> FellowshipInvitation:
        invitation = await self._admission_repository.get_invitation_by_token(token)
        if invitation is None or await self._fellowship_repository.get_by_id(invitation.fellowship_id) is None:
            raise NotFoundException(detail="Invitation not found", error_code=FellowshipErrorCode.INVITATION_NOT_FOUND.value)
        status = invitation.status_at(self._clock())
        if status == InvitationStatus.REVOKED:
            raise GoneException(detail="This invitation was revoked", error_code=FellowshipErrorCode.INVITATION_REVOKED.value)
        if status == InvitationStatus.EXPIRED:
            raise GoneException(detail="This invitation has expired", error_code=FellowshipErrorCode.INVITATION_EXPIRED.value)
        return invitation

    async def _viewer_state(self, *, fellowship_id: UUID, user_id: UUID) -> InvitationViewerState:
        if await self._fellowship_repository.get_membership(fellowship_id=fellowship_id, user_id=user_id) is not None:
            return InvitationViewerState.MEMBER
        if await self._admission_repository.has_active_reentry_restriction(fellowship_id=fellowship_id, user_id=user_id):
            return InvitationViewerState.REENTRY_RESTRICTED
        if await self._admission_repository.get_pending_application(fellowship_id=fellowship_id, user_id=user_id) is not None:
            return InvitationViewerState.PENDING_APPLICATION
        return InvitationViewerState.CAN_JOIN

    @distributed_trace()
    async def resolve_invitation(self, *, auth_user_id: UUID, token: str) -> InvitationPreviewResult:
        """Resolve a link or QR token; both carry the same credential and share its state."""
        user_id = await self._require_end_user_id(auth_user_id)
        invitation = await self._require_usable_invitation(token)
        require_review_boundary(auth_user_id, invitation.fellowship_id)
        fellowship = await self._fellowship_repository.get_by_id(invitation.fellowship_id)
        return InvitationPreviewResult(
            fellowship_id=fellowship.id,
            fellowship_name=fellowship.name,
            fellowship_description=fellowship.description,
            admission_policy=invitation.admission_policy,
            expires_at=invitation.expires_at,
            viewer_state=await self._viewer_state(fellowship_id=fellowship.id, user_id=user_id),
        )

    # --- Admission -------------------------------------------------------------------------
    #
    # Every admission mutation locks the Fellowship row first and performs all checks before
    # writing. Application errors become HTTP responses that the request middleware still
    # commits, so a refused request must leave no partial writes behind.

    async def _lock_fellowship(self, fellowship_id: UUID) -> None:
        if not await self._fellowship_repository.lock_fellowship(fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)

    async def _refuse_unless_admissible(self, *, fellowship_id: UUID, user_id: UUID) -> None:
        if await self._fellowship_repository.get_membership(fellowship_id=fellowship_id, user_id=user_id) is not None:
            raise ConflictErrorException(detail="Already a member of this Fellowship", error_code=FellowshipErrorCode.ALREADY_MEMBER.value)
        if await self._admission_repository.has_active_reentry_restriction(fellowship_id=fellowship_id, user_id=user_id):
            raise ConflictErrorException(
                detail="Reentry is restricted until an Owner or Admin lifts it", error_code=FellowshipErrorCode.REENTRY_RESTRICTED.value
            )

    async def _refuse_when_full(self, fellowship_id: UUID) -> None:
        max_members = await self._capacity_settings.get_max_active_members()
        if max_members <= 0:
            max_members = DEFAULT_FELLOWSHIP_MAX_ACTIVE_MEMBERS
        if await self._fellowship_repository.count_active_members(fellowship_id) >= max_members:
            raise ConflictErrorException(detail="Fellowship is at capacity", error_code=FellowshipErrorCode.FULL.value)

    async def _insert_unassigned_member(self, *, fellowship_id: UUID, user_id: UUID, covenant_accepted_at: datetime) -> FellowshipMembership:
        membership = FellowshipMembership(
            id=uuid4(), fellowship_id=fellowship_id, user_id=user_id, role=FellowshipRole.MEMBER, covenant_accepted_at=covenant_accepted_at
        )
        await self._fellowship_repository.insert_membership(
            {
                "id": membership.id,
                "fellowship_id": fellowship_id,
                "user_id": user_id,
                "role": FellowshipRole.MEMBER.value,
                "covenant_accepted_at": covenant_accepted_at,
            }
        )
        return membership

    @staticmethod
    def _application_result(application: FellowshipApplication) -> ApplicationResult:
        return ApplicationResult.model_validate(application.model_dump())

    @distributed_trace()
    async def join_by_invitation(self, *, auth_user_id: UUID, command: JoinByInvitationCommand) -> AdmissionResult:
        """Admit directly or queue an application, per the invitation's own policy. Never assigns a Group."""
        user_id = await self._require_end_user_id(auth_user_id)
        invitation = await self._require_usable_invitation(command.token)
        require_review_boundary(auth_user_id, invitation.fellowship_id)
        if command.covenant_accepted is not True:
            raise BadRequestException(
                detail="Joining a Fellowship requires explicit Covenant acceptance", error_code=FellowshipErrorCode.COVENANT_REQUIRED.value
            )
        fellowship_id = invitation.fellowship_id
        await self._lock_fellowship(fellowship_id)
        # Re-read under the lock: a revocation or expiry that landed while this request waited must win.
        invitation = await self._require_usable_invitation(command.token)
        await self._refuse_unless_admissible(fellowship_id=fellowship_id, user_id=user_id)
        now = self._clock()
        pending = await self._admission_repository.get_pending_application(fellowship_id=fellowship_id, user_id=user_id)

        if invitation.admission_policy == InvitationAdmissionPolicy.APPROVAL:
            if pending is not None:
                raise ConflictErrorException(detail="An application is already pending", error_code=FellowshipErrorCode.APPLICATION_PENDING.value)
            application = FellowshipApplication(
                id=uuid4(),
                fellowship_id=fellowship_id,
                invitation_id=invitation.id,
                user_id=user_id,
                status=ApplicationStatus.PENDING,
                covenant_accepted_at=now,
                created_at=now,
            )
            await self._admission_repository.insert_application(application.model_dump(exclude={"display_name", "decided_at", "decided_by_user_id"}))
            self._notifications.publish(
                FellowshipNotificationEvent(type=NotificationType.APPLICATION_SUBMITTED, fellowship_id=fellowship_id, actor_user_id=user_id)
            )
            return AdmissionResult(
                outcome=AdmissionOutcome.PENDING_APPROVAL, application=await self._read_application(fellowship_id=fellowship_id, application_id=application.id)
            )

        await self._refuse_when_full(fellowship_id)
        await self._insert_unassigned_member(fellowship_id=fellowship_id, user_id=user_id, covenant_accepted_at=now)
        await self._admission_repository.increment_usage_count(invitation.id)
        if pending is not None:
            await self._admission_repository.decide_application(
                application_id=pending.id, status=ApplicationStatus.CANCELLED, decided_at=now, decided_by_user_id=None
            )
        summary = await self._fellowship_repository.get_membership_summary(fellowship_id=fellowship_id, user_id=user_id)
        assert summary is not None
        capacity = await read_fellowship_capacity(self._capacity_settings)
        return AdmissionResult(outcome=AdmissionOutcome.ADMITTED, fellowship=FellowshipResult.from_summary(summary, capacity=capacity))

    @staticmethod
    def _parse_application_status(value: Optional[str]) -> Optional[ApplicationStatus]:
        if value is None or value == "all":
            return None
        try:
            return ApplicationStatus(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="status must be pending, approved, rejected, cancelled, or all", error_code=FellowshipErrorCode.INVALID_APPLICATION_STATUS.value
            ) from exc

    @distributed_trace()
    async def list_applications(self, *, auth_user_id: UUID, fellowship_id: UUID, status: Optional[str]) -> ApplicationListResult:
        await self._require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        parsed = self._parse_application_status(status)
        applications = await self._admission_repository.list_applications(fellowship_id=fellowship_id, status=parsed)
        return ApplicationListResult(items=[self._application_result(item) for item in applications])

    @distributed_trace()
    async def list_my_applications(self, *, auth_user_id: UUID) -> MyApplicationListResult:
        """The caller's current application states; a later admitted, cancelled, or dismissed attempt hides an older rejection."""
        user_id = await self._require_end_user_id(auth_user_id)
        latest = await self._admission_repository.list_latest_applications_of_user(user_id)
        visible: list[FellowshipApplicationSummary] = []
        for status in (ApplicationStatus.PENDING, ApplicationStatus.REJECTED):
            group = [item for item in latest if item.status == status and item.applicant_dismissed_at is None]
            visible.extend(sorted(group, key=lambda item: (item.decided_at or item.created_at, item.id), reverse=True))
        return MyApplicationListResult(items=[MyApplicationResult.model_validate(item.model_dump()) for item in visible])

    @distributed_trace()
    async def get_my_status(self, *, auth_user_id: UUID, fellowship_id: UUID) -> MyFellowshipStatusResult:
        """The caller's current standing with one Fellowship, for opening an old notification. Never refuses an unknown id."""
        user_id = await self._require_end_user_id(auth_user_id)
        relation = await self._admission_repository.get_relation(fellowship_id=fellowship_id, user_id=user_id)
        return MyFellowshipStatusResult(fellowship_id=fellowship_id, status=relation.standing, application_id=relation.current_application_id)

    async def _require_own_application(self, *, application_id: UUID, user_id: UUID) -> FellowshipApplication:
        application = await self._admission_repository.get_application_of_user(application_id=application_id, user_id=user_id)
        if application is None:
            raise NotFoundException(detail="Application not found", error_code=FellowshipErrorCode.APPLICATION_NOT_FOUND.value)
        return application

    @distributed_trace()
    async def withdraw_application(self, *, auth_user_id: UUID, application_id: UUID) -> ApplicationResult:
        """Cancel the caller's own pending application. Idempotent: repeating it keeps the first withdrawal time."""
        user_id = await self._require_end_user_id(auth_user_id)
        fellowship_id = (await self._require_own_application(application_id=application_id, user_id=user_id)).fellowship_id
        await self._lock_fellowship(fellowship_id)
        # Re-read under the lock: a decision or admission that landed while this request waited must win.
        application = await self._require_own_application(application_id=application_id, user_id=user_id)
        if application.is_withdrawn:
            return self._application_result(application)
        if application.status != ApplicationStatus.PENDING:
            if await self._fellowship_repository.get_membership(fellowship_id=fellowship_id, user_id=user_id) is not None:
                raise ConflictErrorException(detail="Already a member of this Fellowship", error_code=FellowshipErrorCode.ALREADY_MEMBER.value)
            raise ConflictErrorException(detail="Application was already decided", error_code=FellowshipErrorCode.APPLICATION_NOT_PENDING.value)
        await self._admission_repository.decide_application(
            application_id=application.id, status=ApplicationStatus.CANCELLED, decided_at=self._clock(), decided_by_user_id=user_id
        )
        return await self._read_application(fellowship_id=fellowship_id, application_id=application.id)

    @distributed_trace()
    async def dismiss_application_result(self, *, auth_user_id: UUID, application_id: UUID) -> ApplicationResult:
        """Hide the caller's own rejected result from their list. Idempotent; the application itself stays rejected.

        Takes no Fellowship lock: a rejected attempt never changes status, and applying again creates another attempt.
        """
        user_id = await self._require_end_user_id(auth_user_id)
        application = await self._require_own_application(application_id=application_id, user_id=user_id)
        if application.status != ApplicationStatus.REJECTED:
            raise ConflictErrorException(detail="Application was not rejected", error_code=FellowshipErrorCode.APPLICATION_NOT_REJECTED.value)
        await self._admission_repository.dismiss_rejected_application(application_id=application.id, dismissed_at=self._clock())
        return self._application_result(application)

    async def _require_pending_application(self, *, fellowship_id: UUID, application_id: UUID) -> FellowshipApplication:
        application = await self._admission_repository.get_application(fellowship_id=fellowship_id, application_id=application_id)
        if application is None:
            raise NotFoundException(detail="Application not found", error_code=FellowshipErrorCode.APPLICATION_NOT_FOUND.value)
        if application.status != ApplicationStatus.PENDING:
            raise ConflictErrorException(detail="Application was already decided", error_code=FellowshipErrorCode.APPLICATION_NOT_PENDING.value)
        return application

    async def _read_application(self, *, fellowship_id: UUID, application_id: UUID) -> ApplicationResult:
        application = await self._admission_repository.get_application(fellowship_id=fellowship_id, application_id=application_id)
        return self._application_result(application)

    def _publish_decision(self, application: FellowshipApplication, *, approved: bool) -> None:
        # Only a pending application is decided, so a retried decision is refused and never notifies twice.
        self._notifications.publish(
            FellowshipNotificationEvent(
                type=NotificationType.APPLICATION_DECIDED,
                fellowship_id=application.fellowship_id,
                subject_user_id=application.user_id,
                approved=approved,
                application_id=None if approved else application.id,
            )
        )

    @distributed_trace()
    async def approve_application(self, *, auth_user_id: UUID, fellowship_id: UUID, application_id: UUID) -> ApplicationResult:
        """Admit the applicant as an unassigned Member; capacity is checked now, not when they applied."""
        # Lock first so the caller's role is read in the same serialized step as the decision.
        await self._lock_fellowship(fellowship_id)
        manager = await self._require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        application = await self._require_pending_application(fellowship_id=fellowship_id, application_id=application_id)
        await check_applicant(self._end_user_repository, application.user_id, fellowship_id)
        await self._refuse_unless_admissible(fellowship_id=fellowship_id, user_id=application.user_id)
        await self._refuse_when_full(fellowship_id)
        await self._insert_unassigned_member(fellowship_id=fellowship_id, user_id=application.user_id, covenant_accepted_at=application.covenant_accepted_at)
        if application.invitation_id is not None:
            await self._admission_repository.increment_usage_count(application.invitation_id)
        await self._admission_repository.decide_application(
            application_id=application.id, status=ApplicationStatus.APPROVED, decided_at=self._clock(), decided_by_user_id=manager.user_id
        )
        self._publish_decision(application, approved=True)
        return await self._read_application(fellowship_id=fellowship_id, application_id=application.id)

    @distributed_trace()
    async def reject_application(self, *, auth_user_id: UUID, fellowship_id: UUID, application_id: UUID) -> ApplicationResult:
        # Lock first so the caller's role is read in the same serialized step as the decision.
        await self._lock_fellowship(fellowship_id)
        manager = await self._require_manager(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        application = await self._require_pending_application(fellowship_id=fellowship_id, application_id=application_id)
        await self._admission_repository.decide_application(
            application_id=application.id, status=ApplicationStatus.REJECTED, decided_at=self._clock(), decided_by_user_id=manager.user_id
        )
        self._publish_decision(application, approved=False)
        return await self._read_application(fellowship_id=fellowship_id, application_id=application.id)
