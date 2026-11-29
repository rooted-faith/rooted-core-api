"""Publication, prayer, and comment API serializers (camelCase JSON via serialization_alias)."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.fellowship.constants import COMMENT_BODY_MAX_LENGTH, PRAYER_ANSWER_NOTE_MAX_LENGTH, PUBLICATION_BODY_MAX_LENGTH, PUBLICATION_TITLE_MAX_LENGTH


class AudienceRequest(BaseModel):
    """`fellowship` with no Groups, or `groups` with one or more Groups of this Fellowship."""

    scope: str = Field(..., description="fellowship | groups")
    group_ids: list[UUID] = Field(default_factory=list, description="Groups of this Fellowship; empty for a Fellowship-wide audience")


class PublishRequest(BaseModel):
    """A new Post, Share, Announcement, or Prayer request. The author is the signed-in End user."""

    kind: str = Field(..., description="post | share | announcement | prayer")
    title: Optional[str] = Field(default=None, max_length=PUBLICATION_TITLE_MAX_LENGTH)
    body: str = Field(..., min_length=1, max_length=PUBLICATION_BODY_MAX_LENGTH)
    lesson_date: Optional[date] = Field(default=None, description="Shares only: the Daily lesson's calendar date this Share responds to")
    audience: AudienceRequest


class EditPublicationRequest(BaseModel):
    """Replace the text. The audience cannot change: publish anew to reach a wider audience."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, max_length=PUBLICATION_TITLE_MAX_LENGTH)
    body: str = Field(..., min_length=1, max_length=PUBLICATION_BODY_MAX_LENGTH)
    lesson_date: Optional[date] = Field(default=None, description="Shares only")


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
    can_pin: bool = Field(..., serialization_alias="canPin")
    can_comment: bool = Field(..., serialization_alias="canComment")
    can_pray: bool = Field(..., serialization_alias="canPray", description="False once the caller has prayed")
    has_prayed: bool = Field(..., serialization_alias="hasPrayed")
    can_update_prayer_outcome: bool = Field(..., serialization_alias="canUpdatePrayerOutcome")


class PrayerResponse(BaseModel):
    outcome: str = Field(..., description="ongoing | answered")
    answered_at: Optional[datetime] = Field(default=None, serialization_alias="answeredAt")
    answer_note: Optional[str] = Field(default=None, serialization_alias="answerNote")
    prayer_count: Optional[int] = Field(
        default=None, serialization_alias="prayerCount", description="Distinct people who prayed; null on the own-content path; identities are never listed"
    )


class PublicationResponse(BaseModel):
    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    kind: str = Field(..., description="post | share | announcement | prayer")
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = Field(default=None, serialization_alias="lessonDate")
    audience: AudienceResponse
    author: Optional[PublicationAuthorResponse] = None
    status: str = Field(..., description="active | hidden (hidden is shown only to Owners, Admins, and the author)")
    is_pinned: bool = Field(..., serialization_alias="isPinned")
    pinned_at: Optional[datetime] = Field(default=None, serialization_alias="pinnedAt")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    edited_at: Optional[datetime] = Field(default=None, serialization_alias="editedAt")
    prayer: Optional[PrayerResponse] = Field(default=None, description="Prayer requests only")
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
    visible_to_managers: bool = Field(..., serialization_alias="visibleToManagers")


class UpdatePrayerOutcomeRequest(BaseModel):
    """Mark your Prayer request answered (optionally with a note) or ongoing again. Withdrawal is a separate route."""

    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(..., description="ongoing | answered")
    answer_note: Optional[str] = Field(default=None, max_length=PRAYER_ANSWER_NOTE_MAX_LENGTH, description="answered only")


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
