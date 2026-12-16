"""Fellowship application results."""

from datetime import date, datetime, time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.fellowship.constants import (
    AdmissionOutcome,
    ApplicationStatus,
    AudienceScope,
    CareRequestStatus,
    CareTrackingStatus,
    DirectoryScope,
    FellowshipDiscoverability,
    FellowshipRole,
    FellowshipStanding,
    GatheringDestinationMode,
    GatheringFormat,
    GatheringSchedule,
    GroupStatus,
    InvitationAdmissionPolicy,
    InvitationStatus,
    InvitationValidity,
    InvitationViewerState,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
    PublicationVisibility,
    ReportReason,
    ReportStatus,
    RsvpAnswer,
    Weekday,
)
from portal.domain.fellowship.entities import FellowshipMembershipSummary


class FellowshipCapacityResult(BaseModel):
    """Live system-setting capacity limits for Fellowship and Group size."""

    max_active_members: int
    max_group_members: int


class MyGroupResult(BaseModel):
    """Caller's own operating Group summary, or absent when unassigned."""

    id: UUID
    name: str
    member_count: int
    is_group_leader: bool


class FellowshipResult(BaseModel):
    """Single Fellowship with the caller's membership context and live aggregate metadata."""

    id: UUID
    name: str
    description: Optional[str] = None
    discoverability: FellowshipDiscoverability
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    is_primary: bool = False
    active_member_count: int
    operating_group_count: int
    capacity: FellowshipCapacityResult
    my_group: Optional[MyGroupResult] = None

    @classmethod
    def from_summary(
        cls, summary: FellowshipMembershipSummary, *, capacity: FellowshipCapacityResult, primary_fellowship_id: Optional[UUID] = None
    ) -> "FellowshipResult":
        my_group = (
            None
            if summary.my_group is None
            else MyGroupResult(
                id=summary.my_group.id, name=summary.my_group.name, member_count=summary.my_group.member_count, is_group_leader=summary.my_group.is_group_leader
            )
        )
        return cls(
            id=summary.fellowship_id,
            name=summary.name,
            description=summary.description,
            discoverability=summary.discoverability,
            role=summary.role,
            covenant_accepted_at=summary.covenant_accepted_at,
            is_primary=primary_fellowship_id is not None and summary.fellowship_id == primary_fellowship_id,
            active_member_count=summary.active_member_count,
            operating_group_count=summary.operating_group_count,
            capacity=capacity,
            my_group=my_group,
        )


class FellowshipListResult(BaseModel):
    """Fellowships the End user belongs to, plus Primary preference."""

    items: list[FellowshipResult] = Field(default_factory=list)
    primary_fellowship_id: Optional[UUID] = None


class InvitationCreatorResult(BaseModel):
    """Issuing Owner/Admin; nulls after account deletion or when a name is unavailable."""

    user_id: Optional[UUID] = None
    display_name: Optional[str] = None


class InvitationResult(BaseModel):
    """Invitation as seen by its Fellowship's Owners/Admins (includes the shareable token)."""

    id: UUID
    fellowship_id: UUID
    name: Optional[str] = None
    token: str
    admission_policy: InvitationAdmissionPolicy
    validity: InvitationValidity
    status: InvitationStatus
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime
    creator: InvitationCreatorResult
    usage_count: int = 0


class InvitationListResult(BaseModel):
    """Active invitations of one Fellowship, newest first."""

    items: list[InvitationResult] = Field(default_factory=list)


class InvitationPreviewResult(BaseModel):
    """What an invitee sees before joining; never exposes other invitations or member lists."""

    fellowship_id: UUID
    fellowship_name: str
    fellowship_description: Optional[str] = None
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


class MyApplicationResult(BaseModel):
    """The caller's own latest application to one Fellowship."""

    id: UUID
    fellowship_id: UUID
    fellowship_name: str
    status: ApplicationStatus
    created_at: datetime
    decided_at: Optional[datetime] = None


class MyApplicationListResult(BaseModel):
    """The caller's pending applications, then rejected results; the latest change first in each."""

    items: list[MyApplicationResult] = Field(default_factory=list)


class MyFellowshipStatusResult(BaseModel):
    """What one Fellowship is to the caller now; `application_id` only for a pending or rejected attempt."""

    fellowship_id: UUID
    status: FellowshipStanding
    application_id: Optional[UUID] = None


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
    """Members of one Fellowship the caller may read, matching the filters."""

    items: list[MemberResult] = Field(default_factory=list)
    visible_scope: DirectoryScope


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
    """Groups of one Fellowship the caller may read, matching the filters, oldest first."""

    items: list[GroupResult] = Field(default_factory=list)
    visible_scope: DirectoryScope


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
    can_report: bool
    can_pin: bool
    can_comment: bool
    can_pray: bool
    has_prayed: bool
    can_update_prayer_outcome: bool
    can_rsvp: bool


class PrayerResult(BaseModel):
    """A Prayer request's outcome and how many distinct people prayed. Participant identities are never listed.

    `prayer_count` is None on the own-content path, like the comment count: it is the old audience's participation.
    """

    outcome: PrayerOutcome
    answered_at: Optional[datetime] = None
    answer_note: Optional[str] = None
    prayer_count: Optional[int] = None


class GatheringCoordinatesResult(BaseModel):
    latitude: float
    longitude: float


class GatheringDestinationResult(BaseModel):
    """A physical destination in one mode (ROO-236): a readable address, or a display name with a map-share link."""

    mode: GatheringDestinationMode
    name: Optional[str] = None
    address: Optional[str] = None
    map_url: Optional[str] = None
    coordinates: Optional[GatheringCoordinatesResult] = None


class GatheringOnlineResult(BaseModel):
    url: str


class GatheringNextStartResult(BaseModel):
    """When a Gathering next starts, populated when listing with `order=next_start` (ROO-228)."""

    start_date: date
    start_time: time
    time_zone: str
    starts_at: datetime


class GatheringRuleResult(BaseModel):
    """One weekly rule of a Regular gathering (ROO-231); `effective_from` is None for the series-starting arrangement."""

    effective_from: Optional[date] = None
    time_zone: str
    weekday: Weekday
    start_time: time
    format: GatheringFormat
    destination: Optional[GatheringDestinationResult] = None
    online: Optional[GatheringOnlineResult] = None


class GatheringResult(BaseModel):
    """The arrangement, safe for any reader of the publication (a later public representation reuses it). No RSVP data here."""

    schedule: GatheringSchedule
    time_zone: str
    weekday: Optional[Weekday] = None
    start_date: Optional[date] = None
    start_time: time
    starts_at: Optional[datetime] = None
    next_start: Optional[GatheringNextStartResult] = None
    format: GatheringFormat
    destination: Optional[GatheringDestinationResult] = None
    online: Optional[GatheringOnlineResult] = None
    rules: Optional[list[GatheringRuleResult]] = None


class EffectiveOccurrenceResult(BaseModel):
    """One Regular-gathering occurrence after dated rules and exceptions. Identity is `original_date`; never carries RSVP."""

    original_date: date
    start_date: date
    start_time: time
    starts_at: Optional[datetime] = None
    time_zone: str
    format: GatheringFormat
    destination: Optional[GatheringDestinationResult] = None
    online: Optional[GatheringOnlineResult] = None
    is_cancelled: bool = False
    has_exception: bool = False


class OccurrenceListResult(BaseModel):
    """Forward page of a Regular gathering's future occurrences, by original date."""

    items: list[EffectiveOccurrenceResult] = Field(default_factory=list)
    next_after: Optional[date] = Field(default=None, description="Pass as after for the next page; null when the page is short")


class GatheringChangePreviewResult(BaseModel):
    """Before and after occurrences of a proposed occurrence or rule change, plus the exceptions that survive it.

    `apply` returns the same shape as `preview`, so a client can confirm what it saw is what persisted.
    """

    before: list[EffectiveOccurrenceResult] = Field(default_factory=list)
    after: list[EffectiveOccurrenceResult] = Field(default_factory=list)
    preserved_exceptions: list[EffectiveOccurrenceResult] = Field(default_factory=list)


class RsvpCountsResult(BaseModel):
    attending: int
    uncertain: int
    unavailable: int


class RsvpResult(BaseModel):
    """One-time gatherings only. `counts` is None on the own-content path; who answered is never listed."""

    counts: Optional[RsvpCountsResult] = None
    viewer_answer: Optional[RsvpAnswer] = None


class PublicationResult(BaseModel):
    id: UUID
    fellowship_id: UUID
    kind: PublicationKind
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    audience: AudienceResult
    visibility: PublicationVisibility
    author: Optional[PublicationAuthorResult] = None
    status: PublicationStatus
    is_pinned: bool
    pinned_at: Optional[datetime] = None
    created_at: datetime
    edited_at: Optional[datetime] = None
    prayer: Optional[PrayerResult] = None
    gathering: Optional[GatheringResult] = None
    rsvp: Optional[RsvpResult] = None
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
    can_publish_publicly: bool = False
    visible_to_managers: bool = True


class PublicFellowshipResult(BaseModel):
    id: UUID
    name: str


class PublicAuthorResult(BaseModel):
    """Display name only: no End user id, so anonymous readers cannot correlate people across Fellowships."""

    display_name: Optional[str] = None


class PublicPublicationResult(BaseModel):
    """The reduced copy anyone may read (ROO-139).

    Never carries the audience, status, comments or their count, prayer data, RSVP counts or answers,
    viewer actions, or any identity beyond the author's display name. A Gathering keeps its arrangement
    except the online join link (`online` is always None); `format` still says whether it is online or hybrid.
    """

    id: UUID
    fellowship: PublicFellowshipResult
    kind: PublicationKind
    title: Optional[str] = None
    body: str
    author: Optional[PublicAuthorResult] = None
    is_pinned: bool
    created_at: datetime
    edited_at: Optional[datetime] = None
    gathering: Optional[GatheringResult] = None


class PublicPublicationPageResult(BaseModel):
    items: list[PublicPublicationResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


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


class NotificationCategorySettingResult(BaseModel):
    """One switch the caller's current role receives."""

    category: str
    enabled: bool


class NotificationPreferencesResult(BaseModel):
    """The caller's push choices for one Fellowship."""

    fellowship_id: UUID
    paused: bool
    categories: list[NotificationCategorySettingResult] = Field(default_factory=list)


class ReportReceiptResult(BaseModel):
    """What the reporter gets back: their own report, nothing about the publication beyond its id."""

    id: UUID
    publication_id: UUID
    reason: ReportReason
    status: ReportStatus
    created_at: datetime


class ReportTargetResult(BaseModel):
    """Where the reported publication lives and its current state."""

    fellowship_id: UUID
    fellowship_name: Optional[str] = None
    publication_id: UUID
    kind: PublicationKind
    status: PublicationStatus
    audience_scope: AudienceScope
    visibility: PublicationVisibility


class ReportSummaryResult(BaseModel):
    """One row of the platform moderation queue. The reporter is not part of the queue."""

    id: UUID
    reason: ReportReason
    status: ReportStatus
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    target: ReportTargetResult
    open_report_count: int


class ReportPageResult(BaseModel):
    items: list[ReportSummaryResult]
    page: int
    page_size: int
    total: int
    total_pages: int


class ReportReporterResult(BaseModel):
    """Shown to platform Admin Users only; never to the author or Fellowship managers."""

    user_id: UUID
    display_name: Optional[str] = None


class ReportedContentResult(BaseModel):
    """The publication exactly as its author wrote it; review never rewrites it."""

    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    author: Optional[PublicationAuthorResult] = None
    audience: AudienceResult
    created_at: datetime
    edited_at: Optional[datetime] = None
    gathering: Optional[GatheringResult] = None


class ReportDetailResult(ReportSummaryResult):
    """A report with what platform review needs to decide."""

    details: Optional[str] = None
    review_note: Optional[str] = None
    reviewed_by_admin_user_id: Optional[UUID] = None
    reporter: Optional[ReportReporterResult] = None
    content: Optional[ReportedContentResult] = Field(default=None, description="null once the author withdrew it or it is gone")
