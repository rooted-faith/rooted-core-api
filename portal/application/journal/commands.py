"""Application commands and queries for Private Journal."""

import datetime

from pydantic import BaseModel, Field

from portal.domain.journal.constants import (
    DIARY_PAGE_SIZE_DEFAULT,
    DIARY_PAGE_SIZE_MAX,
    PRAYER_PAGE_SIZE_DEFAULT,
    PRAYER_PAGE_SIZE_MAX,
    TIMELINE_PAGE_SIZE_DEFAULT,
    TIMELINE_PAGE_SIZE_MAX,
    TIMELINE_QUERY_MAX_LENGTH,
    JournalSource,
    PersonalPrayerFilter,
    PersonalPrayerStatus,
    ReviewPeriod,
)


class CreateDiaryCommand(BaseModel):
    title: str
    body: str
    date: datetime.date | None = None


class UpdateDiaryCommand(BaseModel):
    title: str | None = None
    body: str | None = None
    date: datetime.date | None = None
    fields_set: frozenset[str] = Field(default_factory=frozenset)


class DiaryListQuery(BaseModel):
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=DIARY_PAGE_SIZE_DEFAULT, ge=1, le=DIARY_PAGE_SIZE_MAX)


class TimelineQuery(BaseModel):
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=TIMELINE_PAGE_SIZE_DEFAULT, ge=1, le=TIMELINE_PAGE_SIZE_MAX)
    source: JournalSource | None = None
    date: datetime.date | None = None
    text: str | None = Field(default=None, max_length=TIMELINE_QUERY_MAX_LENGTH)


class TimelineDatesQuery(BaseModel):
    from_date: datetime.date
    to_date: datetime.date
    source: JournalSource | None = None


class JourneyReviewQuery(BaseModel):
    period: ReviewPeriod = ReviewPeriod.WEEK
    date: datetime.date


class CreatePersonalPrayerCommand(BaseModel):
    title: str
    body: str


class PersonalPrayerListQuery(BaseModel):
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=PRAYER_PAGE_SIZE_DEFAULT, ge=1, le=PRAYER_PAGE_SIZE_MAX)
    prayer_filter: PersonalPrayerFilter = PersonalPrayerFilter.ONGOING


class AddPrayerFollowupCommand(BaseModel):
    body: str


class UpdatePrayerFollowupCommand(BaseModel):
    body: str


class ChangePrayerStatusCommand(BaseModel):
    status: PersonalPrayerStatus
    body: str | None = None
