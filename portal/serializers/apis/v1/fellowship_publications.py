"""Post, Share, and Announcement API serializers (camelCase JSON via serialization_alias)."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.fellowship.constants import PUBLICATION_BODY_MAX_LENGTH, PUBLICATION_TITLE_MAX_LENGTH


class AudienceRequest(BaseModel):
    """`fellowship` with no Groups, or `groups` with one or more Groups of this Fellowship."""

    scope: str = Field(..., description="fellowship | groups")
    group_ids: list[UUID] = Field(default_factory=list, description="Groups of this Fellowship; empty for a Fellowship-wide audience")


class PublishRequest(BaseModel):
    """A new Post, Share, or Announcement. The author is the signed-in End user."""

    kind: str = Field(..., description="post | share | announcement")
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


class PublicationResponse(BaseModel):
    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    kind: str = Field(..., description="post | share | announcement")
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
