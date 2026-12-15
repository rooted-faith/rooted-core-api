"""Application results for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.journal.constants import JournalSource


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
