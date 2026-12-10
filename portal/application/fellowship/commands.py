"""Fellowship application commands."""

from datetime import date, time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.fellowship.constants import OCCURRENCE_PAGE_LIMIT_DEFAULT


class CreateFellowshipCommand(BaseModel):
    """Create a Fellowship; Covenant must be accepted explicitly by the client."""

    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    discoverability: str = Field(default="private")
    covenant_accepted: bool = Field(...)


class UpdateFellowshipSettingsCommand(BaseModel):
    """Owner/Admin partial update of Fellowship name, description, and discoverability."""

    fellowship_id: UUID
    name: Optional[str] = None
    description: Optional[str] = None
    discoverability: Optional[str] = None
    fields_set: frozenset[str] = Field(default_factory=frozenset)


class AcceptCovenantCommand(BaseModel):
    """Explicit Covenant acceptance for an existing membership."""

    fellowship_id: UUID


class SetPrimaryFellowshipCommand(BaseModel):
    """Set the account-synced Primary Fellowship preference."""

    fellowship_id: Optional[UUID] = None


class AdmitMemberCommand(BaseModel):
    """Admit an End user into a Fellowship subject to capacity."""

    fellowship_id: UUID
    user_id: UUID
    role: str = "member"
    covenant_accepted: bool = False


class IssueInvitationCommand(BaseModel):
    """Owner/Admin issues a reusable invitation to the Fellowship (never to a Group)."""

    fellowship_id: UUID
    admission_policy: str
    validity: str = "7d"
    name: Optional[str] = None


class JoinByInvitationCommand(BaseModel):
    """Invitee accepts an invitation; Covenant acceptance must be explicit."""

    token: str
    covenant_accepted: bool


class CreateGroupCommand(BaseModel):
    """Owner/Admin creates a Group with its first Group Leader, who must be an Unassigned Member."""

    fellowship_id: UUID
    name: str = Field(..., min_length=1, max_length=100)
    leader_user_id: UUID


class AssignGroupMemberCommand(BaseModel):
    """Owner/Admin places an Unassigned Member (possibly themselves) into a Group."""

    fellowship_id: UUID
    group_id: UUID
    user_id: UUID


class TransferGroupMemberCommand(BaseModel):
    """Owner/Admin moves a member to another Group of the same Fellowship, or out of Groups (`group_id` None)."""

    fellowship_id: UUID
    user_id: UUID
    group_id: Optional[UUID] = None


class ChangeMemberRoleCommand(BaseModel):
    """Change another person's role; the Owner role only moves through ownership transfer."""

    fellowship_id: UUID
    user_id: UUID
    role: str


class TransferOwnershipCommand(BaseModel):
    """The Owner hands ownership to another member and becomes an Admin."""

    fellowship_id: UUID
    new_owner_user_id: UUID


class MemberFilter(BaseModel):
    """Member list filters; they narrow the caller's authorized view, never widen it."""

    name: Optional[str] = None
    role: Optional[str] = None
    group_id: Optional[UUID] = None
    unassigned: Optional[bool] = None


class GatheringCoordinatesCommand(BaseModel):
    latitude: float
    longitude: float


class GatheringDestinationCommand(BaseModel):
    """A physical destination as submitted; `mode` None means address (clients from before ROO-236)."""

    mode: Optional[str] = None
    name: Optional[str] = None
    address: Optional[str] = None
    map_url: Optional[str] = None
    coordinates: Optional[GatheringCoordinatesCommand] = None


class GatheringCommand(BaseModel):
    """A gathering's arrangement as submitted; the domain checks it (`portal.domain.fellowship.gatherings`)."""

    schedule: str
    time_zone: str
    weekday: Optional[str] = None
    start_date: Optional[date] = None
    start_time: time
    format: str
    destination: Optional[GatheringDestinationCommand] = None
    online_url: Optional[str] = None


class PublishCommand(BaseModel):
    """Publish a Post, Share, Announcement, Prayer request, or Gathering to an explicit audience; the author is the caller."""

    fellowship_id: UUID
    kind: str
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    audience_scope: str
    audience_group_ids: list[UUID] = Field(default_factory=list)
    visibility: str = Field(default="internal", description="internal | public; fixed at publication")
    gathering: Optional[GatheringCommand] = Field(default=None, description="Gatherings only")


class EditPublicationCommand(BaseModel):
    """Replace the author's text (and a Gathering's arrangement). The audience is not editable: a wider audience needs a new publication."""

    fellowship_id: UUID
    publication_id: UUID
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = None
    gathering: Optional[GatheringCommand] = Field(default=None, description="Gatherings only; required for them")


class PublicationListQuery(BaseModel):
    """Narrow the caller's readable publications; filters never widen access."""

    fellowship_id: UUID
    kind: Optional[str] = None
    pinned: Optional[bool] = None
    gathering_schedule: Optional[str] = Field(default=None, description="regular | one_time: Gatherings of that schedule only")
    scope: Optional[str] = Field(default=None, description="fellowship | groups")
    group_id: Optional[UUID] = None
    own: Optional[bool] = None
    order: Optional[str] = Field(default=None, description="published (default) | next_start (upcoming Gatherings by next start)")
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=20, ge=1, le=100)


class PublicPublicationListQuery(BaseModel):
    """Anonymous list of one Fellowship's public publications; filters only narrow."""

    fellowship_id: UUID
    kind: Optional[str] = None
    gathering_schedule: Optional[str] = Field(default=None, description="regular | one_time: Gatherings of that schedule only")
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=20, ge=1, le=100)


class OccurrenceListQuery(BaseModel):
    """Forward page of a Regular gathering's future occurrences (ROO-185)."""

    fellowship_id: UUID
    publication_id: UUID
    after: Optional[date] = Field(default=None, description="Exclusive cursor: previous page's next_after")
    limit: int = Field(default=OCCURRENCE_PAGE_LIMIT_DEFAULT, description="Page size; validated in the service (1–50)")


class OccurrenceChangeCommand(BaseModel):
    """A single Regular-gathering occurrence change, keyed by the occurrence's original local date."""

    fellowship_id: UUID
    publication_id: UUID
    original_date: date
    action: str = Field(..., description="reschedule | update | cancel | restore")
    start_date: Optional[date] = Field(default=None, description="reschedule only: the moved local date")
    start_time: Optional[time] = None
    format: Optional[str] = None
    destination: Optional[GatheringDestinationCommand] = None
    online_url: Optional[str] = None


class RuleChangeCommand(BaseModel):
    """A dated weekly arrangement for a Regular gathering from an inclusive local effective date onward."""

    fellowship_id: UUID
    publication_id: UUID
    effective_from: date
    time_zone: str
    weekday: str
    start_time: time
    format: str
    destination: Optional[GatheringDestinationCommand] = None
    online_url: Optional[str] = None
    preview_weeks: Optional[int] = None


class UpdatePrayerOutcomeCommand(BaseModel):
    """The author marks their Prayer request answered (optionally with a note) or ongoing again."""

    fellowship_id: UUID
    publication_id: UUID
    outcome: str
    answer_note: Optional[str] = None


class RsvpCommand(BaseModel):
    """The caller's answer to a One-time gathering; it replaces their previous answer."""

    fellowship_id: UUID
    publication_id: UUID
    answer: str


class AddCommentCommand(BaseModel):
    """A comment, or an Encouragement on a Prayer request; the author is the caller."""

    fellowship_id: UUID
    publication_id: UUID
    body: str


class CommentListQuery(BaseModel):
    fellowship_id: UUID
    publication_id: UUID
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=50, ge=1, le=100)


class UpdateNotificationPreferencesCommand(BaseModel):
    """The caller changes some of their own switches for one Fellowship; omitted ones stay as they are."""

    fellowship_id: UUID
    paused: Optional[bool] = None
    categories: dict[str, bool] = Field(default_factory=dict)


class UpdateCareTrackingCommand(BaseModel):
    """A care manager sets the follow-up state of another member's care."""

    fellowship_id: UUID
    user_id: UUID
    status: str


class ReportPublicationCommand(BaseModel):
    """A Member reports a publication they read; the reporter is the caller, never a submitted id."""

    fellowship_id: UUID
    publication_id: UUID
    reason: str
    details: Optional[str] = None


class ReportListQuery(BaseModel):
    """The platform moderation queue: one status at a time, open by default."""

    status: str = "open"
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=20, ge=1, le=100)


class ReviewReportCommand(BaseModel):
    """A platform Admin User's decision on one open report."""

    report_id: UUID
    decision: str
    note: Optional[str] = None
