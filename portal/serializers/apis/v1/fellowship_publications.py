"""Publication, prayer, gathering, RSVP, and comment API serializers (camelCase JSON via serialization_alias)."""

from datetime import date, datetime, time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.fellowship.constants import (
    COMMENT_BODY_MAX_LENGTH,
    GATHERING_ADDRESS_MAX_LENGTH,
    GATHERING_DESTINATION_NAME_MAX_LENGTH,
    GATHERING_MAP_URL_MAX_LENGTH,
    GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX,
    GATHERING_ONLINE_URL_MAX_LENGTH,
    GATHERING_TIME_ZONE_MAX_LENGTH,
    PRAYER_ANSWER_NOTE_MAX_LENGTH,
    PUBLICATION_BODY_MAX_LENGTH,
    PUBLICATION_TITLE_MAX_LENGTH,
    PublicationVisibility,
)


class AudienceRequest(BaseModel):
    """`fellowship` with no Groups, or `groups` with one or more Groups of this Fellowship."""

    scope: str = Field(..., description="fellowship | groups")
    group_ids: list[UUID] = Field(default_factory=list, description="Groups of this Fellowship; empty for a Fellowship-wide audience")


class CoordinatesRequest(BaseModel):
    """Deprecated (ROO-236), address mode only: coordinates someone actually resolved; omit them rather than guess."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


class DestinationRequest(BaseModel):
    """A physical destination in exactly one mode (ROO-236): `address`, or `link` with a display name and a map-share link."""

    model_config = ConfigDict(extra="forbid")

    mode: Optional[str] = Field(default=None, description="address | link; omitted means address")
    name: Optional[str] = Field(
        default=None, max_length=GATHERING_DESTINATION_NAME_MAX_LENGTH, description="address: optional venue name; link: required display name"
    )
    address: Optional[str] = Field(default=None, max_length=GATHERING_ADDRESS_MAX_LENGTH, description="address only, required there: readable address")
    map_url: Optional[str] = Field(
        default=None, max_length=GATHERING_MAP_URL_MAX_LENGTH, description="link only, required there: official Google Maps or Apple Maps https share link"
    )
    coordinates: Optional[CoordinatesRequest] = Field(default=None, description="Deprecated; address only")


class OnlineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=1, max_length=GATHERING_ONLINE_URL_MAX_LENGTH, description="http or https join link")


class GatheringRequest(BaseModel):
    """A Regular gathering (weekday + local time) or a One-time gathering (local date + time), in its own IANA time zone."""

    model_config = ConfigDict(extra="forbid")

    schedule: str = Field(..., description="regular | one_time")
    time_zone: str = Field(..., min_length=1, max_length=GATHERING_TIME_ZONE_MAX_LENGTH, description="IANA name, such as Asia/Taipei")
    weekday: Optional[str] = Field(default=None, description="regular only: monday … sunday")
    start_date: Optional[date] = Field(default=None, description="one_time only: local date")
    start_time: time = Field(..., description="Local wall-clock time in whole minutes, HH:MM")
    format: str = Field(..., description="in_person | online | hybrid")
    destination: Optional[DestinationRequest] = Field(default=None, description="in_person and hybrid only")
    online: Optional[OnlineRequest] = Field(default=None, description="online and hybrid only")


class PublishRequest(BaseModel):
    """A new Post, Share, Announcement, Prayer request, or Gathering. The author is the signed-in End user."""

    kind: str = Field(..., description="post | share | announcement | prayer | gathering")
    title: Optional[str] = Field(default=None, max_length=PUBLICATION_TITLE_MAX_LENGTH, description="Required for Gatherings")
    body: str = Field(..., min_length=1, max_length=PUBLICATION_BODY_MAX_LENGTH)
    lesson_date: Optional[date] = Field(default=None, description="Shares only: the Daily lesson's calendar date this Share responds to")
    audience: AudienceRequest
    visibility: str = Field(
        default=PublicationVisibility.INTERNAL.value,
        description="internal | public. public: Owners/Admins only, Fellowship-wide Posts, Announcements, and Gatherings only; fixed once published",
    )
    gathering: Optional[GatheringRequest] = Field(default=None, description="Gatherings only, and required for them")


class EditPublicationRequest(BaseModel):
    """Replace the text, and a Gathering's arrangement. The audience cannot change: publish anew to reach a wider audience."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=PUBLICATION_TITLE_MAX_LENGTH)
    body: str = Field(..., min_length=1, max_length=PUBLICATION_BODY_MAX_LENGTH)
    lesson_date: Optional[date] = Field(default=None, description="Shares only")
    gathering: Optional[GatheringRequest] = Field(default=None, description="Gatherings only, and required for them; the schedule kind is fixed")


class AudienceGroupResponse(BaseModel):
    id: UUID
    name: str
    status: str = Field(..., description="active | archived")


class AudienceResponse(BaseModel):
    scope: str = Field(..., description="fellowship | groups")
    groups: list[AudienceGroupResponse]
    visible_to_managers: bool = Field(
        ..., serialization_alias="visibleToManagers", description="Always true: Owners and Admins read every internal publication"
    )


class PublicationAuthorResponse(BaseModel):
    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class PublicationViewerResponse(BaseModel):
    can_edit: bool = Field(..., serialization_alias="canEdit")
    can_withdraw: bool = Field(..., serialization_alias="canWithdraw")
    can_hide: bool = Field(..., serialization_alias="canHide")
    can_report: bool = Field(..., serialization_alias="canReport", description="Any reader but the author; Group Leaders report what they may not hide")
    can_pin: bool = Field(..., serialization_alias="canPin")
    can_comment: bool = Field(..., serialization_alias="canComment")
    can_pray: bool = Field(..., serialization_alias="canPray", description="False once the caller has prayed")
    has_prayed: bool = Field(..., serialization_alias="hasPrayed")
    can_update_prayer_outcome: bool = Field(..., serialization_alias="canUpdatePrayerOutcome")
    can_rsvp: bool = Field(..., serialization_alias="canRsvp", description="One-time gatherings only; always false for Regular gatherings")


class PrayerResponse(BaseModel):
    outcome: str = Field(..., description="ongoing | answered")
    answered_at: Optional[datetime] = Field(default=None, serialization_alias="answeredAt")
    answer_note: Optional[str] = Field(default=None, serialization_alias="answerNote")
    prayer_count: Optional[int] = Field(
        default=None, serialization_alias="prayerCount", description="Distinct people who prayed; null on the own-content path; identities are never listed"
    )


class CoordinatesResponse(BaseModel):
    latitude: float
    longitude: float


class DestinationResponse(BaseModel):
    """Where people meet in person: a readable address, or a display name with the organizer's map-share link (ROO-236)."""

    mode: str = Field(..., description="address | link")
    name: Optional[str] = Field(default=None, description="address: optional venue name; link: display name")
    address: Optional[str] = Field(default=None, description="address only; null for link")
    map_url: Optional[str] = Field(default=None, serialization_alias="mapUrl", description="link only: the original map-share link to open; null for address")
    coordinates: Optional[CoordinatesResponse] = Field(
        default=None, description="Deprecated: address only, and only when an older client supplied them; never resolved by the server"
    )


class OnlineResponse(BaseModel):
    url: str


class GatheringNextStartResponse(BaseModel):
    """When a Gathering next starts, populated when listing with `order=next_start`."""

    start_date: date = Field(..., serialization_alias="startDate", description="Effective local date in timeZone")
    start_time: time = Field(..., serialization_alias="startTime", description="Effective local HH:MM in timeZone")
    time_zone: str = Field(..., serialization_alias="timeZone")
    starts_at: datetime = Field(..., serialization_alias="startsAt", description="Effective start instant (UTC)")

    @field_serializer("start_time")
    def _minutes(self, value: time) -> str:
        return value.strftime("%H:%M")


class GatheringRuleResponse(BaseModel):
    """One weekly rule of a Regular gathering, in force from `effectiveFrom` (inclusive, local) until the next rule."""

    effective_from: Optional[date] = Field(
        default=None, serialization_alias="effectiveFrom", description="Local date the rule took effect; null for the series-starting arrangement"
    )
    time_zone: str = Field(..., serialization_alias="timeZone")
    weekday: str = Field(..., description="monday … sunday, in timeZone")
    start_time: time = Field(..., serialization_alias="startTime", description="Local HH:MM in timeZone")
    format: str = Field(..., description="in_person | online | hybrid")
    destination: Optional[DestinationResponse] = None
    online: Optional[OnlineResponse] = Field(default=None, description="Always null on public reads")

    @field_serializer("start_time")
    def _minutes(self, value: time) -> str:
        return value.strftime("%H:%M")


class GatheringResponse(BaseModel):
    schedule: str = Field(..., description="regular | one_time")
    time_zone: str = Field(..., serialization_alias="timeZone")
    weekday: Optional[str] = Field(default=None, description="regular only: monday … sunday, in timeZone")
    start_date: Optional[date] = Field(default=None, serialization_alias="startDate", description="one_time only: local date in timeZone")
    start_time: time = Field(..., serialization_alias="startTime", description="Local HH:MM in timeZone")
    starts_at: Optional[datetime] = Field(default=None, serialization_alias="startsAt", description="one_time only: the start instant (UTC)")
    next_start: Optional[GatheringNextStartResponse] = Field(
        default=None, serialization_alias="nextStart", description="Populated when listing with order=next_start (effective next start); null otherwise"
    )
    format: str = Field(..., description="in_person | online | hybrid")
    destination: Optional[DestinationResponse] = None
    online: Optional[OnlineResponse] = None
    rules: Optional[list[GatheringRuleResponse]] = Field(
        default=None, description="regular only: the rule in force today in timeZone, then later rules by effectiveFrom; null for one_time"
    )

    @field_serializer("start_time")
    def _minutes(self, value: time) -> str:
        return value.strftime("%H:%M")


class EffectiveOccurrenceResponse(BaseModel):
    """One Regular-gathering occurrence after dated rules and exceptions. Identity is `originalDate`; never carries RSVP."""

    original_date: date = Field(..., serialization_alias="originalDate", description="Stable identity: the local date under the rule that produced it")
    start_date: date = Field(..., serialization_alias="startDate", description="Effective local date (may differ after a reschedule)")
    start_time: time = Field(..., serialization_alias="startTime", description="Local HH:MM in timeZone")
    starts_at: Optional[datetime] = Field(default=None, serialization_alias="startsAt", description="Start instant (UTC); null when cancelled")
    time_zone: str = Field(..., serialization_alias="timeZone")
    format: str = Field(..., description="in_person | online | hybrid")
    destination: Optional[DestinationResponse] = None
    online: Optional[OnlineResponse] = None
    is_cancelled: bool = Field(..., serialization_alias="isCancelled")
    has_exception: bool = Field(..., serialization_alias="hasException", description="Whether an explicit exception shaped this occurrence")

    @field_serializer("start_time")
    def _minutes(self, value: time) -> str:
        return value.strftime("%H:%M")


class OccurrenceListResponse(BaseModel):
    items: list[EffectiveOccurrenceResponse] = Field(default_factory=list)
    next_after: Optional[date] = Field(
        default=None, serialization_alias="nextAfter", description="Pass as after for the next page; null when the page is short"
    )


class GatheringChangePreviewResponse(BaseModel):
    """Occurrences before and after a proposed change, plus the exceptions it preserves. `apply` returns the same shape."""

    before: list[EffectiveOccurrenceResponse] = Field(default_factory=list)
    after: list[EffectiveOccurrenceResponse] = Field(default_factory=list)
    preserved_exceptions: list[EffectiveOccurrenceResponse] = Field(default_factory=list, serialization_alias="preservedExceptions")


class OccurrenceChangeRequest(BaseModel):
    """Reschedule, update, cancel, or restore one occurrence, identified by its original local date."""

    model_config = ConfigDict(extra="forbid")

    original_date: date = Field(..., description="The occurrence's original local date (its stable identity)")
    action: str = Field(..., description="reschedule | update | cancel | restore")
    start_date: Optional[date] = Field(default=None, description="reschedule only: the moved local date")
    start_time: Optional[time] = Field(default=None, description="reschedule and update: a new local HH:MM")
    format: Optional[str] = Field(default=None, description="update and reschedule: in_person | online | hybrid")
    destination: Optional[DestinationRequest] = Field(default=None, description="in_person and hybrid only")
    online: Optional[OnlineRequest] = Field(default=None, description="online and hybrid only")


class RuleChangeRequest(BaseModel):
    """A dated weekly arrangement for a Regular gathering, in force from `effectiveFrom` onward."""

    model_config = ConfigDict(extra="forbid")

    effective_from: date = Field(..., description="Inclusive local date the new weekly rule takes effect")
    time_zone: str = Field(..., min_length=1, max_length=GATHERING_TIME_ZONE_MAX_LENGTH, description="IANA name, such as Asia/Taipei")
    weekday: str = Field(..., description="monday … sunday, in timeZone")
    start_time: time = Field(..., description="Local wall-clock time in whole minutes, HH:MM")
    format: str = Field(..., description="in_person | online | hybrid")
    destination: Optional[DestinationRequest] = Field(default=None, description="in_person and hybrid only")
    online: Optional[OnlineRequest] = Field(default=None, description="online and hybrid only")
    preview_weeks: Optional[int] = Field(default=None, ge=1, le=GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX, description="Weeks of preview from effectiveFrom")


class RsvpCountsResponse(BaseModel):
    attending: int
    uncertain: int
    unavailable: int


class RsvpResponse(BaseModel):
    counts: Optional[RsvpCountsResponse] = Field(default=None, description="Current members' answers; null on the own-content path")
    viewer_answer: Optional[str] = Field(default=None, serialization_alias="viewerAnswer", description="attending | uncertain | unavailable | null")


class PublicationResponse(BaseModel):
    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    kind: str = Field(..., description="post | share | announcement | prayer | gathering")
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = Field(default=None, serialization_alias="lessonDate")
    audience: AudienceResponse
    visibility: str = Field(..., description="internal | public (public also serves a reduced copy to anyone)")
    author: Optional[PublicationAuthorResponse] = None
    status: str = Field(..., description="active | hidden (hidden is shown only to Owners, Admins, and the author)")
    is_pinned: bool = Field(..., serialization_alias="isPinned")
    pinned_at: Optional[datetime] = Field(default=None, serialization_alias="pinnedAt")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    edited_at: Optional[datetime] = Field(default=None, serialization_alias="editedAt")
    prayer: Optional[PrayerResponse] = Field(default=None, description="Prayer requests only")
    gathering: Optional[GatheringResponse] = Field(default=None, description="Gatherings only")
    rsvp: Optional[RsvpResponse] = Field(default=None, description="One-time gatherings only; Regular gatherings have no RSVP data")
    comment_count: Optional[int] = Field(
        default=None, serialization_alias="commentCount", description="null when the caller reads the publication but not its thread (own-content path)"
    )
    viewer: PublicationViewerResponse


class PublicationPageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[PublicationResponse] = Field(default_factory=list)


class AudienceGroupOptionResponse(BaseModel):
    id: UUID
    name: str


class AudienceOptionsResponse(BaseModel):
    kind: str
    can_publish: bool = Field(..., serialization_alias="canPublish")
    fellowship_wide: bool = Field(..., serialization_alias="fellowshipWide")
    groups: list[AudienceGroupOptionResponse]
    multiple_groups: bool = Field(..., serialization_alias="multipleGroups", description="Whether several of `groups` may be chosen together")
    can_publish_publicly: bool = Field(
        ..., serialization_alias="canPublishPublicly", description="Whether a Fellowship-wide publication of this kind may be public"
    )
    visible_to_managers: bool = Field(..., serialization_alias="visibleToManagers")


class UpdatePrayerOutcomeRequest(BaseModel):
    """Mark your Prayer request answered (optionally with a note) or ongoing again. Withdrawal is a separate route."""

    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(..., description="ongoing | answered")
    answer_note: Optional[str] = Field(default=None, max_length=PRAYER_ANSWER_NOTE_MAX_LENGTH, description="answered only")


class RsvpRequest(BaseModel):
    """Your answer to a One-time gathering; it replaces your previous answer."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(..., description="attending | uncertain | unavailable")


class AddCommentRequest(BaseModel):
    """A comment, or an Encouragement on a Prayer request. The author is the signed-in End user."""

    body: str = Field(..., min_length=1, max_length=COMMENT_BODY_MAX_LENGTH)


class CommentViewerResponse(BaseModel):
    can_withdraw: bool = Field(..., serialization_alias="canWithdraw")


class CommentResponse(BaseModel):
    id: UUID
    publication_id: UUID = Field(..., serialization_alias="publicationId")
    body: str
    author: PublicationAuthorResponse
    created_at: datetime = Field(..., serialization_alias="createdAt")
    viewer: CommentViewerResponse


class CommentPageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[CommentResponse] = Field(default_factory=list)


class PublicFellowshipResponse(BaseModel):
    id: UUID
    name: str


class PublicAuthorResponse(BaseModel):
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class PublicPublicationResponse(BaseModel):
    """The reduced copy anyone may read. No audience, status, comments, prayer, RSVP, viewer actions, or End user ids."""

    id: UUID
    fellowship: PublicFellowshipResponse
    kind: str = Field(..., description="post | announcement | gathering")
    title: Optional[str] = None
    body: str
    author: Optional[PublicAuthorResponse] = Field(default=None, description="null once the author's account is deleted")
    is_pinned: bool = Field(..., serialization_alias="isPinned")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    edited_at: Optional[datetime] = Field(default=None, serialization_alias="editedAt")
    gathering: Optional[GatheringResponse] = Field(
        default=None, description="Gatherings only: the arrangement without the join link (online is always null), never attendance"
    )


class PublicPublicationPageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[PublicPublicationResponse] = Field(default_factory=list)
