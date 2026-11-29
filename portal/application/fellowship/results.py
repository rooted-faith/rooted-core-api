"""Fellowship application results."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.fellowship.constants import (
    AdmissionOutcome,
    ApplicationStatus,
    FellowshipDiscoverability,
    FellowshipRole,
    InvitationAdmissionPolicy,
    InvitationStatus,
    InvitationValidity,
    InvitationViewerState,
)


class FellowshipResult(BaseModel):
    """Single Fellowship with the caller's membership context."""

    id: UUID
    name: str
    discoverability: FellowshipDiscoverability
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    is_primary: bool = False


class FellowshipListResult(BaseModel):
    """Fellowships the End user belongs to, plus Primary preference."""

    items: list[FellowshipResult] = Field(default_factory=list)
    primary_fellowship_id: Optional[UUID] = None


class InvitationResult(BaseModel):
    """Invitation as seen by its Fellowship's Owners/Admins (includes the shareable token)."""

    id: UUID
    fellowship_id: UUID
    token: str
    admission_policy: InvitationAdmissionPolicy
    validity: InvitationValidity
    status: InvitationStatus
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime


class InvitationListResult(BaseModel):
    """Invitations of one Fellowship, newest first."""

    items: list[InvitationResult] = Field(default_factory=list)


class InvitationPreviewResult(BaseModel):
    """What an invitee sees before joining; never exposes other invitations or member lists."""

    fellowship_id: UUID
    fellowship_name: str
    admission_policy: InvitationAdmissionPolicy
    expires_at: Optional[datetime] = None
    viewer_state: InvitationViewerState


class ApplicationResult(BaseModel):
    """Admission application for its applicant or the Fellowship's Owners/Admins."""

    id: UUID
    fellowship_id: UUID
    user_id: UUID
    display_name: Optional[str] = None
    status: ApplicationStatus
    created_at: datetime
    decided_at: Optional[datetime] = None


class ApplicationListResult(BaseModel):
    """Applications of one Fellowship, oldest first."""

    items: list[ApplicationResult] = Field(default_factory=list)


class AdmissionResult(BaseModel):
    """Outcome of accepting an invitation: admitted (with membership) or pending approval (with application)."""

    outcome: AdmissionOutcome
    fellowship: Optional[FellowshipResult] = None
    application: Optional[ApplicationResult] = None
