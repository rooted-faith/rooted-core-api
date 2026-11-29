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
    GroupStatus,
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


class MemberResult(BaseModel):
    """One Fellowship member as seen in Member and Group administration."""

    user_id: UUID
    display_name: Optional[str] = None
    role: FellowshipRole
    group_id: Optional[UUID] = None
    group_name: Optional[str] = None
    is_group_leader: bool
    joined_at: datetime


class MemberListResult(BaseModel):
    """Members of one Fellowship matching the filters."""

    items: list[MemberResult] = Field(default_factory=list)


class GroupLeaderResult(BaseModel):
    """A person carrying Group Leader responsibility for a Group."""

    user_id: UUID
    display_name: Optional[str] = None


class GroupResult(BaseModel):
    """Group summary; `awaiting_group_leader` is true for an operating Group with no Group Leader."""

    id: UUID
    fellowship_id: UUID
    name: str
    status: GroupStatus
    member_count: int
    max_members: int
    leaders: list[GroupLeaderResult] = Field(default_factory=list)
    awaiting_group_leader: bool
    created_at: datetime


class GroupListResult(BaseModel):
    """Groups of one Fellowship matching the filters, oldest first."""

    items: list[GroupResult] = Field(default_factory=list)


class GroupDetailResult(GroupResult):
    """Group with its current members."""

    members: list[MemberResult] = Field(default_factory=list)


class OwnershipTransferResult(BaseModel):
    """Both sides of an ownership handover."""

    previous_owner: MemberResult
    owner: MemberResult


class ReentryRestrictionResult(BaseModel):
    """An active reentry restriction after administrative removal."""

    user_id: UUID
    display_name: Optional[str] = None
    restricted_at: datetime
    restricted_by_user_id: Optional[UUID] = None


class ReentryRestrictionListResult(BaseModel):
    """Active reentry restrictions of one Fellowship."""

    items: list[ReentryRestrictionResult] = Field(default_factory=list)
