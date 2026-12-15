"""Domain entities for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from portal.domain.journal.constants import JournalSource, PersonalPrayerStatus, PrayerEventKind, PrayerProgressKind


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
    """A private prayer matter; `title` and `body` are the original writing and never change after creation.

    Archive is separate from `status`: an archived prayer keeps its status and is read-only until restored.
    """

    id: UUID
    user_id: UUID
    date: date
    title: str
    body: str
    status: PersonalPrayerStatus
    archived_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None


class PrayerEvent(BaseModel):
    """One dated item of a Personal prayer's history; only a `followup` may be edited or deleted alone.

    `body` is the followup text or the optional explanation of a status change. `from_status` and `to_status` are set
    only on a status change.
    """

    id: UUID
    prayer_id: UUID
    kind: PrayerEventKind
    date: date
    body: str | None = None
    from_status: PersonalPrayerStatus | None = None
    to_status: PersonalPrayerStatus | None = None
    created_at: datetime
    updated_at: datetime


class PersonalPrayerSummary(PersonalPrayer):
    last_activity_at: datetime
    followup_count: int
    latest_event: PrayerEvent | None = None


class PrayerProgress(BaseModel):
    """One Journey review item: a prayer's original creation, a followup, or a status change.

    `id` is the prayer's id when `kind` is `created`, otherwise the event's id.
    """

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
