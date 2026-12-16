"""Fellowship domain entities."""

from datetime import UTC, date, datetime, time
from typing import Optional
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from portal.domain.fellowship.constants import (
    ApplicationStatus,
    AudienceScope,
    CareRequestStatus,
    CareTrackingStatus,
    CommentStatus,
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
    NotificationCategory,
    OccurrenceExceptionKind,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
    PublicationVisibility,
    ReportReason,
    ReportStatus,
    Weekday,
    leads_group,
)


class Fellowship(BaseModel):
    """Invitation-based community that may contain Groups."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: Optional[str] = None
    discoverability: FellowshipDiscoverability
    is_deleted: bool = False


class FellowshipMembership(BaseModel):
    """An End user's participation in one Fellowship."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    user_id: UUID
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    group_id: Optional[UUID] = None
    is_deleted: bool = False


class FellowshipGroupSummary(BaseModel):
    """Caller's own operating Group summary for Fellowship reads (ROO-195)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    member_count: int
    is_group_leader: bool


class FellowshipMembershipSummary(BaseModel):
    """Membership plus Fellowship fields and live aggregate counts for list/detail reads."""

    model_config = ConfigDict(from_attributes=True)

    fellowship_id: UUID
    name: str
    description: Optional[str] = None
    discoverability: FellowshipDiscoverability
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    is_primary: bool = False
    active_member_count: int = 0
    operating_group_count: int = 0
    my_group: Optional[FellowshipGroupSummary] = None


class FellowshipInvitation(BaseModel):
    """Reusable invitation; its link and QR code carry the same token."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    name: Optional[str] = None
    token: str
    admission_policy: InvitationAdmissionPolicy
    validity: InvitationValidity
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime
    created_by_user_id: Optional[UUID] = None
    creator_display_name: Optional[str] = None
    usage_count: int = 0

    def status_at(self, now: datetime) -> InvitationStatus:
        """Revocation wins over expiry; a permanent invitation never expires."""
        if self.revoked_at is not None:
            return InvitationStatus.REVOKED
        if self.expires_at is not None and self.expires_at <= now:
            return InvitationStatus.EXPIRED
        return InvitationStatus.ACTIVE


class FellowshipApplication(BaseModel):
    """An invitee's request to be admitted through an approval invitation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    invitation_id: Optional[UUID] = None
    user_id: UUID
    display_name: Optional[str] = None
    status: ApplicationStatus
    covenant_accepted_at: datetime
    created_at: datetime
    decided_at: Optional[datetime] = None
    decided_by_user_id: Optional[UUID] = Field(
        default=None, description="Deciding Owner/Admin, or the applicant who withdrew; null when cancelled by direct admission or dissolution"
    )

    @property
    def is_withdrawn(self) -> bool:
        """Cancelled by the applicant, as opposed to by direct admission or dissolution."""
        return self.status == ApplicationStatus.CANCELLED and self.decided_by_user_id == self.user_id


class FellowshipApplicationSummary(BaseModel):
    """An applicant's latest attempt at one Fellowship, without reviewer or invitation details."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    fellowship_name: str
    status: ApplicationStatus
    created_at: datetime
    decided_at: Optional[datetime] = None
    applicant_dismissed_at: Optional[datetime] = Field(default=None, description="When the applicant removed this rejected result from their own view")


class FellowshipRelation(BaseModel):
    """One person's newest membership and newest application at one Fellowship, which may be dissolved."""

    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    fellowship_is_dissolved: bool = False
    membership_began_at: Optional[datetime] = None
    membership_is_active: bool = False
    application_id: Optional[UUID] = None
    application_status: Optional[ApplicationStatus] = None
    application_created_at: Optional[datetime] = None
    application_decided_by_user_id: Optional[UUID] = None
    application_dismissed_at: Optional[datetime] = None

    @property
    def standing(self) -> FellowshipStanding:
        """The latest event wins, so an older result never comes back."""
        has_membership = self.membership_began_at is not None
        if not has_membership and self.application_id is None:
            return FellowshipStanding.UNAVAILABLE
        if self.fellowship_is_dissolved:
            return FellowshipStanding.DISSOLVED
        if self.membership_is_active:
            return FellowshipStanding.MEMBER
        if self.application_id is not None and not (has_membership and self.membership_began_at > self.application_created_at):
            if self.application_status == ApplicationStatus.PENDING:
                return FellowshipStanding.PENDING
            if self.application_status == ApplicationStatus.REJECTED:
                return FellowshipStanding.REJECTED if self.application_dismissed_at is None else FellowshipStanding.DISMISSED
            if self.application_status == ApplicationStatus.CANCELLED and self.application_decided_by_user_id == self.user_id:
                return FellowshipStanding.WITHDRAWN
        return FellowshipStanding.MEMBERSHIP_ENDED if has_membership else FellowshipStanding.UNAVAILABLE

    @property
    def current_application_id(self) -> Optional[UUID]:
        """The attempt the applicant still sees in their own list; None when the standing is not about one."""
        return self.application_id if self.standing in (FellowshipStanding.PENDING, FellowshipStanding.REJECTED) else None


class FellowshipGroup(BaseModel):
    """A Group within one Fellowship; its identity is never reused for a reorganized Group."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    name: str
    archived_at: Optional[datetime] = None
    created_at: datetime

    @property
    def status(self) -> GroupStatus:
        return GroupStatus.ARCHIVED if self.archived_at is not None else GroupStatus.ACTIVE


class FellowshipMember(BaseModel):
    """One active membership with the person's display name, for Member and Group administration."""

    model_config = ConfigDict(from_attributes=True)

    membership_id: UUID
    fellowship_id: UUID
    user_id: UUID
    display_name: Optional[str] = None
    role: FellowshipRole
    group_id: Optional[UUID] = None
    joined_at: datetime

    @property
    def is_group_leader(self) -> bool:
        return leads_group(self.role, self.group_id)


class FellowshipReentryRestriction(BaseModel):
    """An active block on invitation-based reentry, created by administrative removal."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    user_id: UUID
    display_name: Optional[str] = None
    restricted_by_user_id: Optional[UUID] = None
    created_at: datetime


class GatheringCoordinates(BaseModel):
    """Deprecated (ROO-236): a point an older client supplied for map previews. The server never invents one."""

    model_config = ConfigDict(from_attributes=True)

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class GatheringDestination(BaseModel):
    """Where people meet in person, in exactly one mode (ROO-236).

    Address mode carries a readable address members copy or hand to a navigation App (an optional venue name and
    deprecated coordinates stay for compatibility). Link mode carries a display name and the organizer's original
    map-share link, and no address. Stored rows say which mode they are by which of address and link is set.
    """

    model_config = ConfigDict(from_attributes=True)

    mode: GatheringDestinationMode = GatheringDestinationMode.ADDRESS
    name: Optional[str] = Field(default=None, description="Address mode: optional venue name. Link mode: required display name")
    address: Optional[str] = Field(default=None, description="Address mode only: readable address")
    map_url: Optional[str] = Field(default=None, description="Link mode only: official Google Maps or Apple Maps https share link, as pasted")
    coordinates: Optional[GatheringCoordinates] = Field(default=None, description="Address mode only, deprecated")


class Gathering(BaseModel):
    """A gathering's arrangement, kept in its own IANA time zone.

    A Regular gathering has a weekday and local time; a One-time gathering has a local date and time.
    Wall-clock values are stored, never a UTC hour, so daylight-saving changes keep the local time.
    """

    model_config = ConfigDict(from_attributes=True)

    schedule: GatheringSchedule
    time_zone: str
    weekday: Optional[Weekday] = None
    start_date: Optional[date] = None
    start_time: time
    format: GatheringFormat
    destination: Optional[GatheringDestination] = None
    online_url: Optional[str] = None

    def starts_at(self) -> Optional[datetime]:
        """The One-time gathering's start instant; a Regular gathering has no single one."""
        if self.schedule != GatheringSchedule.ONE_TIME or self.start_date is None:
            return None
        return datetime.combine(self.start_date, self.start_time, tzinfo=ZoneInfo(self.time_zone)).astimezone(UTC)


class GatheringRuleVersion(BaseModel):
    """A Regular gathering's fixed arrangement from an inclusive local effective date onward (ROO-137).

    Earlier dates keep earlier arrangements. The series-starting row on `publication_gathering` is the
    arrangement before the earliest version.
    """

    model_config = ConfigDict(from_attributes=True)

    effective_from: date
    time_zone: str
    weekday: Weekday
    start_time: time
    format: GatheringFormat
    destination: Optional[GatheringDestination] = None
    online_url: Optional[str] = None


class GatheringRule(BaseModel):
    """A Regular gathering's weekly arrangement as readers see it (ROO-231).

    `effective_from` is the inclusive local date the rule took effect, or None for the series-starting arrangement.
    """

    effective_from: Optional[date] = None
    time_zone: str
    weekday: Weekday
    start_time: time
    format: GatheringFormat
    destination: Optional[GatheringDestination] = None
    online_url: Optional[str] = None


class GatheringOccurrenceException(BaseModel):
    """One explicit exception keyed by the occurrence's original local date (stable identity)."""

    model_config = ConfigDict(from_attributes=True)

    original_date: date
    kind: OccurrenceExceptionKind
    start_date: Optional[date] = Field(default=None, description="override only: moved local date; null means the original date")
    start_time: Optional[time] = None
    format: Optional[GatheringFormat] = None
    destination: Optional[GatheringDestination] = None
    online_url: Optional[str] = None


class EffectiveOccurrence(BaseModel):
    """One Regular gathering occurrence after applying dated rules and exceptions. Never carries RSVP."""

    model_config = ConfigDict(from_attributes=True)

    original_date: date = Field(description="Stable identity: the local calendar date under the rule that produced it")
    start_date: date = Field(description="Effective local date (may differ after reschedule)")
    start_time: time
    time_zone: str
    format: GatheringFormat
    destination: Optional[GatheringDestination] = None
    online_url: Optional[str] = None
    is_cancelled: bool = False
    has_exception: bool = False

    def starts_at(self) -> Optional[datetime]:
        """Start instant when not cancelled; None when cancelled."""
        if self.is_cancelled:
            return None
        return datetime.combine(self.start_date, self.start_time, tzinfo=ZoneInfo(self.time_zone)).astimezone(UTC)


class GatheringNextStart(BaseModel):
    """When a Gathering next starts: effective local date/time, IANA zone, and UTC instant (ROO-228)."""

    start_date: date
    start_time: time
    time_zone: str
    starts_at: datetime


class RsvpCounts(BaseModel):
    """Current members' answers to a One-time gathering; who answered is never listed."""

    attending: int = 0
    uncertain: int = 0
    unavailable: int = 0


class Publication(BaseModel):
    """A Post, Share, Announcement, Prayer request, or Gathering in one Fellowship, addressed to an explicit audience.

    The audience is fixed at publication: editing never changes it, and a wider audience needs a new
    publication. `audience_group_ids` is empty for a Fellowship-wide audience. The prayer fields are
    set for Prayer requests only, `gathering` for Gatherings only; the counts are read-time aggregates.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    kind: PublicationKind
    author_user_id: Optional[UUID] = None
    author_membership_id: Optional[UUID] = Field(
        default=None, description="The author's membership when publishing; own-content rights end with it, and a rejoin does not restore them"
    )
    author_display_name: Optional[str] = None
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    audience_scope: AudienceScope
    audience_group_ids: list[UUID] = Field(default_factory=list)
    visibility: PublicationVisibility = Field(default=PublicationVisibility.INTERNAL, description="Fixed at publication; public needs may_publish_publicly")
    status: PublicationStatus = PublicationStatus.ACTIVE
    pinned_at: Optional[datetime] = None
    created_at: datetime
    edited_at: Optional[datetime] = None
    prayer_outcome: Optional[PrayerOutcome] = None
    answered_at: Optional[datetime] = None
    answer_note: Optional[str] = None
    prayer_count: int = Field(default=0, description="Distinct End users who prayed; retries never add to it")
    comment_count: int = Field(default=0, description="Comments not withdrawn")
    gathering: Optional[Gathering] = None
    rsvp_counts: Optional[RsvpCounts] = Field(default=None, description="One-time gatherings only")

    @property
    def is_one_time_gathering(self) -> bool:
        """Only One-time gatherings take RSVPs; Regular gatherings and every other kind never do."""
        return self.kind == PublicationKind.GATHERING and self.gathering is not None and self.gathering.schedule == GatheringSchedule.ONE_TIME


class PublicationComment(BaseModel):
    """A comment on one publication; on a Prayer request it is an Encouragement. It never moves to another publication."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    publication_id: UUID
    fellowship_id: UUID
    author_user_id: Optional[UUID] = None
    author_membership_id: Optional[UUID] = Field(default=None, description="Withdrawal follows this membership, like publication authorship")
    author_display_name: Optional[str] = None
    body: str
    status: CommentStatus = CommentStatus.ACTIVE
    created_at: datetime


class PublicationReader(BaseModel):
    """What one current member may read in a Fellowship's publication lists, derived from `can_read_publication`."""

    fellowship_id: UUID
    user_id: UUID
    membership_id: UUID = Field(description="Own publications are those written under this membership")
    reads_everything: bool = Field(description="Owners/Admins read every publication that is not withdrawn")
    group_ids: list[UUID] = Field(default_factory=list, description="Operating Groups whose active content this member reads")


class FellowshipCareRequest(BaseModel):
    """A Member's own request for care, tied to one membership; acknowledgement never cancels it."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    membership_id: UUID
    status: CareRequestStatus
    created_at: datetime
    cancelled_at: Optional[datetime] = None
    acknowledged_at: Optional[datetime] = None
    acknowledged_by_user_id: Optional[UUID] = None


class FellowshipCareTracking(BaseModel):
    """Manager-originated follow-up for one membership; no free-text notes."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    membership_id: UUID
    status: CareTrackingStatus
    created_at: datetime
    identified_by_user_id: Optional[UUID] = None
    status_updated_at: datetime
    status_updated_by_user_id: Optional[UUID] = None


class FellowshipNotificationPreference(BaseModel):
    """One End user's push choices for one Fellowship, keyed by their membership (ROO-143).

    One switch per `NotificationCategory` (field name = category value) plus a pause for the whole
    Fellowship. Every switch starts on. Nothing here touches OS push permission, Devices, or the
    device-local daily devotional reminder, and pausing never limits what the member may read.
    """

    model_config = ConfigDict(from_attributes=True)

    membership_id: UUID
    paused: bool = False
    announcements: bool = True
    schedule_changes: bool = True
    comments: bool = True
    prayers: bool = True
    group_and_role_changes: bool = True
    applications: bool = True
    awaiting_group_leader: bool = True
    care_requests: bool = True

    @classmethod
    def defaults(cls, membership_id: UUID) -> "FellowshipNotificationPreference":
        return cls(membership_id=membership_id)

    def is_enabled(self, category: NotificationCategory) -> bool:
        return bool(getattr(self, category.value))


class FellowshipReport(BaseModel):
    """A Member's confidential report on one publication (ROO-145).

    It points at its target (Fellowship and publication) rather than copying it, so platform review sees
    the publication as it is now. The reporter's identity never reaches the author or Fellowship managers;
    a report alone never hides, deletes, or suspends anything.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    publication_id: UUID
    reporter_user_id: Optional[UUID] = Field(default=None, description="Reporting End user; null after account deletion")
    reporter_membership_id: Optional[UUID] = Field(default=None, description="Membership the report was made under")
    reason: ReportReason
    details: Optional[str] = None
    status: ReportStatus = ReportStatus.OPEN
    created_at: datetime
    reviewed_at: Optional[datetime] = None
    reviewed_by_admin_user_id: Optional[UUID] = Field(default=None, description="Platform Admin User (auth.user.id) who reviewed it")
    review_note: Optional[str] = None


class FellowshipReportRecord(FellowshipReport):
    """A report with the target context platform review needs, read in one query."""

    fellowship_name: Optional[str] = Field(default=None, description="Kept for dissolved Fellowships too")
    publication_kind: PublicationKind
    publication_status: PublicationStatus
    publication_audience_scope: AudienceScope
    publication_visibility: PublicationVisibility
    reporter_display_name: Optional[str] = None
    open_report_count: int = Field(default=0, description="Open reports on the same publication, this one included")
