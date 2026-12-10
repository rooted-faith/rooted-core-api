"""Gathering arrangement rules (ADR 0017, ROO-135).

Schedules are wall-clock values in the gathering's own IANA time zone, never the viewer's device or
a stored UTC hour. A physical destination is either a readable address or a named map-share link
(ROO-236); it never carries fields of the other mode, and nothing is geocoded or invented.
"""

from datetime import UTC, date, datetime, time
from functools import cache
from typing import Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, available_timezones

from portal.domain.fellowship.constants import GatheringDestinationMode, GatheringFormat, GatheringSchedule, Weekday
from portal.domain.fellowship.entities import Gathering, GatheringDestination
from portal.domain.fellowship.map_links import is_supported_map_url

_DESTINATION_FORMATS = frozenset({GatheringFormat.IN_PERSON, GatheringFormat.HYBRID})
_ONLINE_FORMATS = frozenset({GatheringFormat.ONLINE, GatheringFormat.HYBRID})


class GatheringRuleError(ValueError):
    """A gathering arrangement that cannot be saved; the message says which part is wrong."""


# System zoneinfo trees (common on Linux CI) may list these; they are not IANA Area/Location names.
_NON_IANA_ZONE_NAMES = frozenset({"localtime", "posixrules"})


@cache
def _iana_time_zones() -> frozenset[str]:
    return frozenset(available_timezones()) - _NON_IANA_ZONE_NAMES


def resolve_time_zone(name: str) -> ZoneInfo:
    """Only names from the IANA database: ZoneInfo alone also opens paths such as "localtime"."""
    if (
        not name
        or name in _NON_IANA_ZONE_NAMES
        or "\\" in name
        or name.startswith("/")
        or any(part in ("", ".", "..") for part in name.split("/"))
        or name not in _iana_time_zones()
    ):
        raise GatheringRuleError("time_zone must be an IANA time zone name, such as Asia/Taipei")
    return ZoneInfo(name)


def _time_zone(name: str) -> ZoneInfo:
    return resolve_time_zone(name)


def require_existing_local_time(start_date: date, start_time: time, zone: ZoneInfo) -> None:
    """Refuse a wall-clock time that daylight saving skips; a repeated one means its first occurrence (fold 0)."""
    local = datetime.combine(start_date, start_time, tzinfo=zone)
    if local.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
        raise GatheringRuleError(f"{start_date.isoformat()} {start_time.strftime('%H:%M')} does not exist in {zone.key} (daylight saving skips it)")


def _enum[E](enum: type[E], value: str, field: str) -> E:
    try:
        return enum(value)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum)
        raise GatheringRuleError(f"{field} must be one of: {allowed}") from exc


def _require_existing_local_time(start_date: date, start_time: time, zone: ZoneInfo) -> None:
    require_existing_local_time(start_date, start_time, zone)


def _clean(text: Optional[str]) -> Optional[str]:
    stripped = (text or "").strip()
    return stripped or None


def _destination(destination: Optional[GatheringDestination], gathering_format: GatheringFormat) -> Optional[GatheringDestination]:
    if gathering_format not in _DESTINATION_FORMATS:
        if destination is not None:
            raise GatheringRuleError("An online gathering has no physical destination")
        return None
    if destination is None:
        raise GatheringRuleError("In-person and hybrid gatherings need a physical destination")
    name = _clean(destination.name)
    address = _clean(destination.address)
    map_url = _clean(destination.map_url)
    if destination.mode == GatheringDestinationMode.ADDRESS:
        if map_url is not None:
            raise GatheringRuleError("An address destination has no map link; use mode link for a named map link")
        if address is None:
            raise GatheringRuleError("A destination needs a readable address")
        return GatheringDestination(mode=GatheringDestinationMode.ADDRESS, name=name, address=address, coordinates=destination.coordinates)
    if address is not None or destination.coordinates is not None:
        raise GatheringRuleError("A map-link destination has no address or coordinates; use mode address for a readable address")
    if name is None:
        raise GatheringRuleError("A map-link destination needs a display name")
    if map_url is None or not is_supported_map_url(map_url):
        raise GatheringRuleError("A map-link destination needs an official Google Maps or Apple Maps https share link as its map link")
    return GatheringDestination(mode=GatheringDestinationMode.LINK, name=name, map_url=map_url)


def parse_destination_mode(value: Optional[str]) -> GatheringDestinationMode:
    """A destination's mode as submitted; clients from before ROO-236 send none, which means address."""
    if value is None:
        return GatheringDestinationMode.ADDRESS
    return _enum(GatheringDestinationMode, value, "destination.mode")


def _online_url(url: Optional[str], gathering_format: GatheringFormat) -> Optional[str]:
    url = _clean(url)
    if gathering_format not in _ONLINE_FORMATS:
        if url is not None:
            raise GatheringRuleError("An in-person gathering has no online join link")
        return None
    if url is None:
        raise GatheringRuleError("Online and hybrid gatherings need an online join link")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(character.isspace() for character in url):
        raise GatheringRuleError("The online join link must be an http or https web address")
    return url


def build_gathering(
    *,
    schedule: str,
    time_zone: str,
    weekday: Optional[str],
    start_date: Optional[date],
    start_time: time,
    format: str,
    destination: Optional[GatheringDestination],
    online_url: Optional[str],
) -> Gathering:
    """Check one arrangement and return it normalized, or raise `GatheringRuleError`."""
    parsed_schedule = _enum(GatheringSchedule, schedule, "schedule")
    zone = _time_zone(time_zone)
    if start_time.second or start_time.microsecond or start_time.tzinfo is not None:
        raise GatheringRuleError("start_time is a local time in whole minutes, such as 19:30")
    parsed_weekday = None
    if parsed_schedule == GatheringSchedule.REGULAR:
        if weekday is None:
            raise GatheringRuleError("A Regular gathering needs a weekday")
        if start_date is not None:
            raise GatheringRuleError("A Regular gathering repeats weekly and has no start date")
        parsed_weekday = _enum(Weekday, weekday, "weekday")
    else:
        if start_date is None:
            raise GatheringRuleError("A One-time gathering needs a start date")
        if weekday is not None:
            raise GatheringRuleError("A One-time gathering has a date, not a weekday")
        _require_existing_local_time(start_date, start_time, zone)
    gathering_format = _enum(GatheringFormat, format, "format")
    return Gathering(
        schedule=parsed_schedule,
        time_zone=zone.key,
        weekday=parsed_weekday,
        start_date=start_date,
        start_time=start_time,
        format=gathering_format,
        destination=_destination(destination, gathering_format),
        online_url=_online_url(online_url, gathering_format),
    )
