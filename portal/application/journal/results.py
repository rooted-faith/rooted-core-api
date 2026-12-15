"""Application results for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.journal.constants import JournalSource, PersonalPrayerStatus, PrayerEventKind, PrayerProgressKind, ReviewPeriod


class DiaryResult(BaseModel):
    id: UUID
    date: date
    title: str
    body: str
    created_at: datetime
    updated_at: datetime


class DiaryPageResult(BaseModel):
    items: list[DiaryResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


class TimelinePassageResult(BaseModel):
    start: str
    end: str
    ref: str | None = None


class TimelineRecordResult(BaseModel):
    source: JournalSource
    id: UUID
    date: date
    title: str | None = None
    body: str | None = None
    reflects: list[str] | None = None
    reflect_prompts: list[str] | None = None
    passage: TimelinePassageResult | None = None
    created_at: datetime
    updated_at: datetime


class TimelinePageResult(BaseModel):
    items: list[TimelineRecordResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


class TimelineDatesResult(BaseModel):
    from_date: date
    to_date: date
    dates: list[date] = Field(default_factory=list)


class PrayerEventResult(BaseModel):
    id: UUID
    kind: PrayerEventKind
    date: date
    body: str | None = None
    from_status: PersonalPrayerStatus | None = None
    to_status: PersonalPrayerStatus | None = None
    created_at: datetime
    updated_at: datetime


class PersonalPrayerResult(BaseModel):
    id: UUID
    date: date
    title: str
    body: str
    status: PersonalPrayerStatus
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    events: list[PrayerEventResult] = Field(default_factory=list)


class PersonalPrayerSummaryResult(BaseModel):
    id: UUID
    date: date
    title: str
    body: str
    status: PersonalPrayerStatus
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime
    followup_count: int
    latest_event: PrayerEventResult | None = None


class PersonalPrayerPageResult(BaseModel):
    items: list[PersonalPrayerSummaryResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int


class PrayerProgressResult(BaseModel):
    kind: PrayerProgressKind
    id: UUID
    date: date
    prayer_id: UUID
    prayer_title: str
    body: str | None = None
    from_status: PersonalPrayerStatus | None = None
    to_status: PersonalPrayerStatus | None = None
    created_at: datetime
    updated_at: datetime


class JourneyReviewResult(BaseModel):
    period: ReviewPeriod
    from_date: date
    to_date: date
    diaries: list[TimelineRecordResult] = Field(default_factory=list)
    devotion_responses: list[TimelineRecordResult] = Field(default_factory=list)
    prayer_progress: list[PrayerProgressResult] = Field(default_factory=list)
