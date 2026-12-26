from datetime import date
from uuid import uuid4

import pytest

from portal.domain.devotion.streak import count_streak

USER = uuid4()


def _days(*days: int) -> list[date]:
    return [date(2026, 9, day) for day in days]


@pytest.mark.parametrize(
    ("encounter_dates", "longest", "current", "last"),
    [
        ([], 0, 0, None),
        (_days(9), 1, 1, date(2026, 9, 9)),
        (_days(7, 8, 9, 10), 4, 4, date(2026, 9, 10)),
        (_days(1, 2, 3, 6, 7), 3, 2, date(2026, 9, 7)),
        (_days(1, 3, 5), 1, 1, date(2026, 9, 5)),
        ([date(2026, 2, 28), date(2026, 3, 1)], 2, 2, date(2026, 3, 1)),
    ],
    ids=["none", "one", "one run", "longer earlier run", "gaps", "across a month"],
)
def test_the_streak_is_counted_from_the_encounter_days(encounter_dates, longest, current, last):
    streak = count_streak(USER, encounter_dates)

    assert (streak.longest_streak, streak.current_streak_length, streak.last_encounter_date) == (longest, current, last)
