"""Calendar boundaries of a Journey review period."""

from calendar import monthrange
from datetime import date

from portal.domain.app.constants import WeekStart
from portal.domain.journal.constants import ReviewPeriod


def review_period_range(period: ReviewPeriod, anchor: date, week_start: WeekStart) -> tuple[date, date]:
    """Inclusive first and last dates of the week or calendar month containing `anchor`."""
    if period == ReviewPeriod.MONTH:
        return anchor.replace(day=1), anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
    days_into_week = anchor.weekday() if week_start == "monday" else (anchor.weekday() + 1) % 7
    first = anchor.toordinal() - days_into_week
    # Clamped: `date` cannot represent days outside years 1-9999.
    return date.fromordinal(max(first, date.min.toordinal())), date.fromordinal(min(first + 6, date.max.toordinal()))
