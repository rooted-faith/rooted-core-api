"""Domain entities for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from portal.domain.journal.constants import JournalSource, PersonalPrayerStatus, PrayerEventKind


class DiaryEntry(BaseModel):
    id: UUID
    user_id: UUID
    date: date
    title: str
    body: str
    created_at: datetime
    updated_at: datetime


class TimelinePassage(BaseModel):
    start: str
    end: str
    ref: str | None = None


class TimelineRecord(BaseModel):
    """One Journal timeline record: a Diary entry or a Daily devotion response, read from its canonical table."""

    source: JournalSource
    id: UUID
    date: date
    title: str | None = None
    body: str | None = None
    reflects: list[str] | None = None
    reflect_prompts: list[str] | None = None
    passage: TimelinePassage | None = None
    created_at: datetime
    updated_at: datetime


class PersonalPrayer(BaseModel):
    """A private prayer matter; `title` and `body` are the original writing and never change after creation."""

    id: UUID
    user_id: UUID
    date: date
    title: str
    body: str
    status: PersonalPrayerStatus
    created_at: datetime
    updated_at: datetime


class PrayerEvent(BaseModel):
    """One dated item of a Personal prayer's history."""

    id: UUID
    prayer_id: UUID
    kind: PrayerEventKind
    date: date
    body: str
    created_at: datetime
    updated_at: datetime


class PersonalPrayerSummary(PersonalPrayer):
    last_activity_at: datetime
    followup_count: int
    latest_event: PrayerEvent | None = None
