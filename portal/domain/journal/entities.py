"""Domain entities for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from portal.domain.journal.constants import JournalSource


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
