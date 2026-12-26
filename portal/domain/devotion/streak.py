"""Encounter streaks counted from the Encounter days themselves, so a day credited out of order joins its neighbours (ADR 0020)."""

from collections.abc import Sequence
from datetime import date, timedelta
from uuid import UUID

from portal.domain.devotion.entities import EncounterStreak


def count_streak(user_id: UUID, encounter_dates: Sequence[date]) -> EncounterStreak:
    """`encounter_dates` ascending and distinct. The current length is the run ending on the latest day."""
    longest = 0
    run = 0
    previous: date | None = None
    for encounter_date in encounter_dates:
        run = run + 1 if previous == encounter_date - timedelta(days=1) else 1
        longest = max(longest, run)
        previous = encounter_date
    return EncounterStreak(user_id=user_id, longest_streak=longest, current_streak_length=run, last_encounter_date=previous)
