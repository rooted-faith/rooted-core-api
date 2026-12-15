"""Private Journal API serializers (camelCase JSON via serialization_alias)."""

import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.journal.constants import (
    DIARY_BODY_MAX_LENGTH,
    DIARY_TITLE_MAX_LENGTH,
    PRAYER_BODY_MAX_LENGTH,
    PRAYER_FOLLOWUP_BODY_MAX_LENGTH,
    PRAYER_STATUS_EXPLANATION_MAX_LENGTH,
    PRAYER_TITLE_MAX_LENGTH,
    JournalSource,
    PersonalPrayerStatus,
    PrayerEventKind,
    PrayerProgressKind,
    ReviewPeriod,
)


class CreateDiaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., max_length=DIARY_TITLE_MAX_LENGTH)
    body: str = Field(..., max_length=DIARY_BODY_MAX_LENGTH)
    date: datetime.date | None = None


class UpdateDiaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=DIARY_TITLE_MAX_LENGTH)
    body: str | None = Field(default=None, max_length=DIARY_BODY_MAX_LENGTH)
    date: datetime.date | None = None

    @model_validator(mode="after")
    def _reject_explicit_null_date(self) -> "UpdateDiaryRequest":
        if "date" in self.model_fields_set and self.date is None:
            raise ValueError("date cannot be null")
        return self


class DiaryResponse(BaseModel):
    id: UUID
    date: datetime.date
    title: str
    body: str
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")


class DiaryPageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[DiaryResponse] = Field(default_factory=list)


class TimelinePassageResponse(BaseModel):
    start: str
    end: str
    ref: str | None = None


class TimelineRecordResponse(BaseModel):
    source: JournalSource
    id: UUID
    date: datetime.date
    title: str | None = None
    body: str | None = None
    reflects: list[str] | None = None
    reflect_prompts: list[str] | None = Field(default=None, serialization_alias="reflectPrompts")
    passage: TimelinePassageResponse | None = None
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")


class TimelinePageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[TimelineRecordResponse] = Field(default_factory=list)


class TimelineDatesResponse(BaseModel):
    from_date: datetime.date = Field(..., serialization_alias="from")
    to_date: datetime.date = Field(..., serialization_alias="to")
    dates: list[datetime.date] = Field(default_factory=list)


class CreatePersonalPrayerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., max_length=PRAYER_TITLE_MAX_LENGTH)
    body: str = Field(..., max_length=PRAYER_BODY_MAX_LENGTH)


class PrayerFollowupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(..., max_length=PRAYER_FOLLOWUP_BODY_MAX_LENGTH)


class ChangePrayerStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: PersonalPrayerStatus
    body: str | None = Field(default=None, max_length=PRAYER_STATUS_EXPLANATION_MAX_LENGTH, description="Optional explanation kept with the transition")


class PrayerEventResponse(BaseModel):
    id: UUID
    kind: PrayerEventKind
    date: datetime.date
    body: str | None = Field(default=None, description="Followup text, or the optional explanation of a status change")
    from_status: PersonalPrayerStatus | None = Field(default=None, serialization_alias="fromStatus", description="status_change only")
    to_status: PersonalPrayerStatus | None = Field(default=None, serialization_alias="toStatus", description="status_change only")
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")


class PersonalPrayerResponse(BaseModel):
    id: UUID
    date: datetime.date
    title: str
    body: str
    status: PersonalPrayerStatus
    archived_at: datetime.datetime | None = Field(default=None, serialization_alias="archivedAt", description="Set while archived (read-only)")
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")
    events: list[PrayerEventResponse] = Field(default_factory=list)


class PersonalPrayerSummaryResponse(BaseModel):
    id: UUID
    date: datetime.date
    title: str
    body: str
    status: PersonalPrayerStatus
    archived_at: datetime.datetime | None = Field(default=None, serialization_alias="archivedAt", description="Set while archived (read-only)")
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")
    last_activity_at: datetime.datetime = Field(..., serialization_alias="lastActivityAt")
    followup_count: int = Field(..., serialization_alias="followupCount")
    latest_event: PrayerEventResponse | None = Field(default=None, serialization_alias="latestEvent")


class PersonalPrayerPageResponse(PaginationBaseResponseModel):
    total_pages: int = Field(..., serialization_alias="totalPages")
    items: list[PersonalPrayerSummaryResponse] = Field(default_factory=list)


class PrayerProgressResponse(BaseModel):
    kind: PrayerProgressKind
    id: UUID = Field(..., description="The prayer's id when kind is created, otherwise the event's id")
    date: datetime.date
    prayer_id: UUID = Field(..., serialization_alias="prayerId")
    prayer_title: str = Field(..., serialization_alias="prayerTitle")
    body: str | None = Field(default=None, description="Original prayer, followup text, or the optional explanation of a status change")
    from_status: PersonalPrayerStatus | None = Field(default=None, serialization_alias="fromStatus", description="status_change only")
    to_status: PersonalPrayerStatus | None = Field(default=None, serialization_alias="toStatus", description="status_change only")
    created_at: datetime.datetime = Field(..., serialization_alias="createdAt")
    updated_at: datetime.datetime = Field(..., serialization_alias="updatedAt")


class JourneyReviewResponse(BaseModel):
    period: ReviewPeriod
    from_date: datetime.date = Field(..., serialization_alias="from")
    to_date: datetime.date = Field(..., serialization_alias="to")
    diaries: list[TimelineRecordResponse] = Field(default_factory=list)
    devotion_responses: list[TimelineRecordResponse] = Field(default_factory=list, serialization_alias="devotionResponses")
    prayer_progress: list[PrayerProgressResponse] = Field(default_factory=list, serialization_alias="prayerProgress")
