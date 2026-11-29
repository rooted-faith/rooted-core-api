"""Fellowship application results."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.fellowship.constants import (
    AdmissionOutcome,
    ApplicationStatus,
    AudienceScope,
    CareRequestStatus,
    CareTrackingStatus,
    FellowshipDiscoverability,
    FellowshipRole,
    GroupStatus,
    InvitationAdmissionPolicy,
    InvitationStatus,
    InvitationValidity,
    InvitationViewerState,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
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


class AudienceGroupResult(BaseModel):
    """One Group a publication is addressed to; archived Groups keep their history."""

    id: UUID
    name: str
    status: GroupStatus


class AudienceResult(BaseModel):
    """The fixed audience. Owners and Admins can read every internal publication, whatever its audience."""

    scope: AudienceScope
    groups: list[AudienceGroupResult] = Field(default_factory=list)
    visible_to_managers: bool = True


class PublicationAuthorResult(BaseModel):
    user_id: UUID
    display_name: Optional[str] = None


class PublicationViewerResult(BaseModel):
    """What the caller may do with this publication, from the same rules the server enforces."""

    can_edit: bool
    can_withdraw: bool
    can_hide: bool
    can_pin: bool
    can_comment: bool
    can_pray: bool
    has_prayed: bool
    can_update_prayer_outcome: bool


class PrayerResult(BaseModel):
    """A Prayer request's outcome and how many distinct people prayed. Participant identities are never listed.

    `prayer_count` is None on the own-content path, like the comment count: it is the old audience's participation.
    """

    outcome: PrayerOutcome
    answered_at: Optional[datetime] = None
    answer_note: Optional[str] = None
    prayer_count: Optional[int] = None


class PublicationResult(BaseModel):
    id: UUID
    fellowship_id: UUID
    kind: PublicationKind
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    audience: AudienceResult
    author: Optional[PublicationAuthorResult] = None
    status: PublicationStatus
    is_pinned: bool
    pinned_at: Optional[datetime] = None
    created_at: datetime
    edited_at: Optional[datetime] = None
    prayer: Optional[PrayerResult] = None
    comment_count: Optional[int] = None
    viewer: PublicationViewerResult


class PublicationPageResult(BaseModel):
    items: list[PublicationResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


class CommentViewerResult(BaseModel):
    can_withdraw: bool


class CommentResult(BaseModel):
    id: UUID
    publication_id: UUID
    body: str
    author: PublicationAuthorResult
    created_at: datetime
    viewer: CommentViewerResult


class CommentPageResult(BaseModel):
    items: list[CommentResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


class AudienceGroupOptionResult(BaseModel):
    id: UUID
    name: str


class AudienceOptionsResult(BaseModel):
    """Audiences the caller may choose for a new publication of `kind`."""

    kind: PublicationKind
    can_publish: bool
    fellowship_wide: bool
    groups: list[AudienceGroupOptionResult] = Field(default_factory=list)
    multiple_groups: bool
    visible_to_managers: bool = True


class CareRequestResult(BaseModel):
    """A member's own open care request and whether a manager has acknowledged it."""

    id: UUID
    status: CareRequestStatus
    requested_at: datetime
    acknowledged_at: Optional[datetime] = None
    acknowledged_by_user_id: Optional[UUID] = None


class MyCareRequestResult(BaseModel):
    """The caller's own open request; manager tracking is never part of the member's view."""

    request: Optional[CareRequestResult] = None


class CareTrackingResult(BaseModel):
    """Manager follow-up state with who identified the need and who last changed the state."""

    status: CareTrackingStatus
    identified_at: datetime
    identified_by_user_id: Optional[UUID] = None
    updated_at: datetime
    updated_by_user_id: Optional[UUID] = None


class CareRecordResult(BaseModel):
    """One member's care as a care manager sees it: the member's request and the managers' tracking, side by side."""

    user_id: UUID
    display_name: Optional[str] = None
    group_id: Optional[UUID] = None
    request: Optional[CareRequestResult] = None
    tracking: Optional[CareTrackingResult] = None


class CareRecordListResult(BaseModel):
    """Members with an open request or tracking, within the caller's care authority."""

    items: list[CareRecordResult] = Field(default_factory=list)
