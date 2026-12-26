"""Grace period rules (ADR 0020): a lesson started before local midnight may be finished until 00:30 in the starting time zone."""

from datetime import UTC, date, datetime, time, timedelta, timezone
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

_GRACE_PERIOD_END = time(0, 30)
_LAST_ZONE_TO_REACH_A_DATE = timezone(timedelta(hours=-12))


@cache
def _iana_time_zones() -> frozenset[str]:
    # Some Linux zoneinfo trees list "localtime", which is the server's own zone and not an IANA name.
    return frozenset(available_timezones()) - {"localtime"}


def parse_time_zone(name: str | None) -> ZoneInfo | None:
    return ZoneInfo(name) if name in _iana_time_zones() else None


def grace_period_end(lesson_date: date, zone: ZoneInfo) -> datetime:
    """The UTC instant of 00:30 on the day after the lesson. Where a clock change skips 00:30, it is 30 minutes after midnight."""
    return datetime.combine(lesson_date + timedelta(days=1), _GRACE_PERIOD_END, tzinfo=zone).astimezone(UTC)


def has_ended_in_every_zone(lesson_date: date, now: datetime) -> bool:
    return (now.astimezone(_LAST_ZONE_TO_REACH_A_DATE) - timedelta(minutes=30)).date() > lesson_date
