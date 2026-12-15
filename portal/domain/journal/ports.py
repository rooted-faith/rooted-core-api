"""Repository ports for Private Journal."""

from datetime import date
from typing import Protocol
from uuid import UUID

from portal.domain.journal.constants import JournalSource, PersonalPrayerFilter, PersonalPrayerStatus
from portal.domain.journal.entities import DiaryEntry, PersonalPrayer, PersonalPrayerSummary, PrayerEvent, PrayerProgress, TimelineRecord


class DiaryRepositoryPort(Protocol):
    async def create(self, *, user_id: UUID, entry_date: date, title: str, body: str) -> DiaryEntry: ...

    async def get_for_user(self, *, user_id: UUID, diary_id: UUID) -> DiaryEntry | None: ...

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[DiaryEntry], int]: ...

    async def update_for_user(self, *, user_id: UUID, diary_id: UUID, title: str, body: str, entry_date: date) -> DiaryEntry | None: ...

    async def delete_for_user(self, *, user_id: UUID, diary_id: UUID) -> bool: ...


class JournalTimelineRepositoryPort(Protocol):
    async def list_for_user(
        self,
        *,
        user_id: UUID,
        source: JournalSource | None,
        record_date: date | None,
        text: str | None,
        locale_id: UUID | None,
        locale_code: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[TimelineRecord], int]: ...

    async def list_for_user_in_range(
        self, *, user_id: UUID, from_date: date, to_date: date, locale_id: UUID | None, locale_code: str | None
    ) -> list[TimelineRecord]:
        """Every record dated within the inclusive range, unpaginated, in timeline order."""
        ...

    async def get_for_user(
        self, *, user_id: UUID, source: JournalSource, record_id: UUID, locale_id: UUID | None, locale_code: str | None
    ) -> TimelineRecord | None: ...

    async def list_record_dates(self, *, user_id: UUID, from_date: date, to_date: date, source: JournalSource | None) -> list[date]: ...


class PersonalPrayerRepositoryPort(Protocol):
    """Every method is scoped to `user_id`: another End user's prayer reads as missing."""

    async def create(self, *, user_id: UUID, prayer_date: date, title: str, body: str) -> PersonalPrayer: ...

    async def get_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None: ...

    async def lock_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        """Lock the prayer until the request commits and return its current state; call before every history write."""
        ...

    async def list_for_user(
        self, *, user_id: UUID, prayer_filter: PersonalPrayerFilter, page: int, page_size: int
    ) -> tuple[list[PersonalPrayerSummary], int]: ...

    async def list_events_for_user(self, *, user_id: UUID, prayer_id: UUID) -> list[PrayerEvent]: ...

    async def list_progress_for_user(self, *, user_id: UUID, from_date: date, to_date: date) -> list[PrayerProgress]:
        """Every creation, followup, and status change dated within the inclusive range, archived prayers included, newest written first."""
        ...

    async def add_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date, body: str) -> PrayerEvent | None: ...

    async def update_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID, body: str) -> PrayerEvent | None: ...

    async def delete_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID) -> bool: ...

    async def change_status_for_user(
        self, *, user_id: UUID, prayer_id: UUID, from_status: PersonalPrayerStatus, to_status: PersonalPrayerStatus, event_date: date, body: str | None
    ) -> PersonalPrayer | None:
        """Change the status and record the transition; None when the prayer is missing, archived, or no longer `from_status`."""
        ...

    async def archive_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        """Archive and record it; None when the prayer is missing or already archived."""
        ...

    async def restore_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        """Restore and record it; None when the prayer is missing or not archived."""
        ...

    async def delete_for_user(self, *, user_id: UUID, prayer_id: UUID) -> bool:
        """Delete the original and its whole history."""
        ...
