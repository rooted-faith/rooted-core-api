"""Journey review calendar periods: week-start preference and month, year, and calendar-limit boundaries."""

from datetime import date

import pytest

from portal.domain.journal.constants import ReviewPeriod
from portal.domain.journal.review_period import review_period_range


@pytest.mark.parametrize(
    ("anchor", "week_start", "expected"),
    [
        # 2026-12-13 is a Sunday: it opens a Sunday-start week and closes a Monday-start one.
        (date(2026, 12, 13), "sunday", (date(2026, 12, 13), date(2026, 12, 19))),
        (date(2026, 12, 13), "monday", (date(2026, 12, 7), date(2026, 12, 13))),
        (date(2026, 12, 14), "sunday", (date(2026, 12, 13), date(2026, 12, 19))),
        (date(2026, 12, 14), "monday", (date(2026, 12, 14), date(2026, 12, 20))),
        (date(2026, 12, 19), "sunday", (date(2026, 12, 13), date(2026, 12, 19))),
        # Weeks cross month and year ends.
        (date(2027, 1, 1), "sunday", (date(2026, 12, 27), date(2027, 1, 2))),
        (date(2027, 1, 1), "monday", (date(2026, 12, 28), date(2027, 1, 3))),
        # The calendar has no day before 0001-01-01 (a Monday) or after 9999-12-31 (a Friday).
        (date.min, "sunday", (date.min, date(1, 1, 6))),
        (date.max, "monday", (date(9999, 12, 27), date.max)),
    ],
)
def test_week_contains_the_anchor_and_follows_week_start(anchor: date, week_start: str, expected: tuple[date, date]) -> None:
    assert review_period_range(ReviewPeriod.WEEK, anchor, week_start) == expected


@pytest.mark.parametrize(
    ("anchor", "expected"),
    [
        (date(2026, 12, 31), (date(2026, 12, 1), date(2026, 12, 31))),
        (date(2027, 1, 1), (date(2027, 1, 1), date(2027, 1, 31))),
        (date(2026, 2, 10), (date(2026, 2, 1), date(2026, 2, 28))),
        (date(2028, 2, 10), (date(2028, 2, 1), date(2028, 2, 29))),
        (date.max, (date(9999, 12, 1), date.max)),
    ],
)
def test_month_follows_calendar_boundaries(anchor: date, expected: tuple[date, date]) -> None:
    assert review_period_range(ReviewPeriod.MONTH, anchor, "sunday") == expected
