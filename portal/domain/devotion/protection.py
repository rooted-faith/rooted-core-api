"""Which Daily lesson dates keep their Scripture, Reflection questions, and assignment (ADR 0019)."""

from datetime import date, timedelta

PROTECTED_DAYS_FROM_TODAY = 7


def protected_through(today: date) -> date:
    """The last protected date. `today` is the UTC date; every earlier date is protected too."""
    return today + timedelta(days=PROTECTED_DAYS_FROM_TODAY - 1)
