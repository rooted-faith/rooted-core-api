"""Admin Fellowship report (moderation queue) serializers (ROO-145)."""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.fellowship.constants import REPORT_REVIEW_NOTE_MAX_LENGTH
from portal.serializers.apis.v1.fellowship_publications import AudienceResponse, GatheringResponse, PublicationAuthorResponse


class AdminFellowshipReportQuery(BaseModel):
    status: str = Field(default="open", description="open | dismissed | content_hidden")
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=20, ge=1, le=100)


class AdminFellowshipReportTarget(BaseModel):
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    fellowship_name: Optional[str] = Field(default=None, serialization_alias="fellowshipName")
    publication_id: UUID = Field(..., serialization_alias="publicationId")
    kind: str = Field(..., description="post | share | announcement | prayer | gathering")
    status: str = Field(..., description="The publication now: active | hidden | withdrawn")
    audience_scope: str = Field(..., serialization_alias="audienceScope", description="fellowship | groups")
    visibility: str = Field(..., description="internal | public")


class AdminFellowshipReportItem(BaseModel):
    id: UUID
    reason: str = Field(..., description="spam | harassment | hate | sexual_content | violence_or_harm | privacy_disclosure | other")
    status: str = Field(..., description="open | dismissed | content_hidden")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    reviewed_at: Optional[datetime] = Field(default=None, serialization_alias="reviewedAt")
    target: AdminFellowshipReportTarget
    open_report_count: int = Field(..., serialization_alias="openReportCount", description="Open reports on the same publication, this one included")


class AdminFellowshipReportPages(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[AdminFellowshipReportItem] = Field(default_factory=list)


class AdminFellowshipReportReporter(BaseModel):
    user_id: UUID = Field(..., serialization_alias="userId", description="End user id; never shown to the author or Fellowship managers")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class AdminFellowshipReportedContent(BaseModel):
    title: Optional[str] = None
    body: str
    lesson_date: Optional[date] = Field(default=None, serialization_alias="lessonDate")
    author: Optional[PublicationAuthorResponse] = Field(default=None, description="null after the author deleted their account")
    audience: AudienceResponse
    created_at: datetime = Field(..., serialization_alias="createdAt")
    edited_at: Optional[datetime] = Field(default=None, serialization_alias="editedAt")
    gathering: Optional[GatheringResponse] = Field(default=None, description="Gatherings only")


class AdminFellowshipReportDetail(AdminFellowshipReportItem):
    details: Optional[str] = None
    review_note: Optional[str] = Field(default=None, serialization_alias="reviewNote")
    reviewed_by_admin_user_id: Optional[UUID] = Field(default=None, serialization_alias="reviewedByAdminUserId")
    reporter: Optional[AdminFellowshipReportReporter] = Field(default=None, description="null after the reporter deleted their account")
    content: Optional[AdminFellowshipReportedContent] = Field(default=None, description="null once the author withdrew it or it is gone")


class AdminFellowshipReportReview(BaseModel):
    """`dismiss` leaves the publication as it is; `hide` hides the whole publication and closes every report open on it."""

    model_config = ConfigDict(extra="forbid")

    decision: str = Field(..., description="dismiss | hide")
    note: Optional[str] = Field(default=None, max_length=REPORT_REVIEW_NOTE_MAX_LENGTH, description="Internal note for other reviewers")
