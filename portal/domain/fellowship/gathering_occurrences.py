"""Regular gathering occurrence expansion, dated rule versions, and exceptions (ADR 0017 / ROO-137).

Occurrences are identified by their original local calendar date under the rule that produced them.
Wall-clock times stay in the gathering's IANA zone; expansion never freezes a UTC weekly hour.
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

from portal.domain.fellowship.constants import GATHERING_NEXT_START_LOOKAHEAD_WEEKS, GatheringSchedule, OccurrenceExceptionKind, Weekday
from portal.domain.fellowship.entities import (
    EffectiveOccurrence,
    Gathering,
    GatheringDestination,
    GatheringNextStart,
    GatheringOccurrenceException,
    GatheringRule,
    GatheringRuleVersion,
)
from portal.domain.fellowship.gatherings import GatheringRuleError, build_gathering, require_existing_local_time, resolve_time_zone

_WEEKDAY_INDEX = {Weekday.MONDAY: 0, Weekday.TUESDAY: 1, Weekday.WEDNESDAY: 2, Weekday.THURSDAY: 3, Weekday.FRIDAY: 4, Weekday.SATURDAY: 5, Weekday.SUNDAY: 6}


def local_today(time_zone: str, now: datetime) -> date:
    """The calendar date at `now` in the gathering's IANA zone."""
    return now.astimezone(ZoneInfo(time_zone)).date()


def _weekday_dates(weekday: Weekday, range_from: date, range_to: date) -> list[date]:
    if range_to < range_from:
        return []
    target = _WEEKDAY_INDEX[weekday]
    first = range_from + timedelta(days=(target - range_from.weekday()) % 7)
    dates: list[date] = []
    current = first
    while current <= range_to:
        dates.append(current)
        current += timedelta(days=7)
    return dates


def _sorted_versions(versions: Sequence[GatheringRuleVersion]) -> list[GatheringRuleVersion]:
    return sorted(versions, key=lambda item: item.effective_from)


def rule_for_date(base: Gathering, versions: Sequence[GatheringRuleVersion], on: date) -> Gathering:
    """The weekly arrangement in force on `on` (inclusive effective dates)."""
    if base.schedule.value != "regular" or base.weekday is None:
        raise GatheringRuleError("Only a Regular gathering has dated weekly rules")
    chosen = base
    for version in _sorted_versions(versions):
        if version.effective_from <= on:
            chosen = Gathering(
                schedule=base.schedule,
                time_zone=version.time_zone,
                weekday=version.weekday,
                start_date=None,
                start_time=version.start_time,
                format=version.format,
                destination=version.destination,
                online_url=version.online_url,
            )
        else:
            break
    return chosen


def original_occurrence_dates(base: Gathering, versions: Sequence[GatheringRuleVersion], *, range_from: date, range_to: date) -> list[date]:
    """Local calendar dates of original weekly occurrences in the inclusive range."""
    if range_to < range_from:
        return []
    ordered = _sorted_versions(versions)
    boundaries = [range_from]
    for version in ordered:
        if range_from < version.effective_from <= range_to:
            boundaries.append(version.effective_from)
    boundaries.append(range_to + timedelta(days=1))

    originals: list[date] = []
    for index in range(len(boundaries) - 1):
        segment_from = boundaries[index]
        segment_to = boundaries[index + 1] - timedelta(days=1)
        if segment_to < segment_from:
            continue
        arrangement = rule_for_date(base, versions, segment_from)
        assert arrangement.weekday is not None
        originals.extend(_weekday_dates(arrangement.weekday, segment_from, segment_to))
    return sorted(set(originals))


def _apply_exception(arrangement: Gathering, exception: GatheringOccurrenceException) -> EffectiveOccurrence:
    if exception.kind == OccurrenceExceptionKind.CANCELLED:
        return EffectiveOccurrence(
            original_date=exception.original_date,
            start_date=exception.original_date,
            start_time=arrangement.start_time,
            time_zone=arrangement.time_zone,
            format=arrangement.format,
            destination=arrangement.destination,
            online_url=arrangement.online_url,
            is_cancelled=True,
            has_exception=True,
        )

    start_date = exception.start_date if exception.start_date is not None else exception.original_date
    start_time = exception.start_time if exception.start_time is not None else arrangement.start_time
    gathering_format = exception.format if exception.format is not None else arrangement.format
    if exception.format is not None:
        destination = exception.destination
        online_url = exception.online_url
    else:
        destination = exception.destination if exception.destination is not None else arrangement.destination
        online_url = exception.online_url if exception.online_url is not None else arrangement.online_url

    zone = resolve_time_zone(arrangement.time_zone)
    require_existing_local_time(start_date, start_time, zone)
    return EffectiveOccurrence(
        original_date=exception.original_date,
        start_date=start_date,
        start_time=start_time,
        time_zone=arrangement.time_zone,
        format=gathering_format,
        destination=destination,
        online_url=online_url,
        is_cancelled=False,
        has_exception=True,
    )


def _build_effective_occurrence(arrangement: Gathering, original_date: date, exception: Optional[GatheringOccurrenceException]) -> EffectiveOccurrence:
    if exception is not None:
        return _apply_exception(arrangement, exception)
    zone = resolve_time_zone(arrangement.time_zone)
    require_existing_local_time(original_date, arrangement.start_time, zone)
    return EffectiveOccurrence(
        original_date=original_date,
        start_date=original_date,
        start_time=arrangement.start_time,
        time_zone=arrangement.time_zone,
        format=arrangement.format,
        destination=arrangement.destination,
        online_url=arrangement.online_url,
        is_cancelled=False,
        has_exception=False,
    )


def expand_occurrences(
    base: Gathering, versions: Sequence[GatheringRuleVersion], exceptions: Sequence[GatheringOccurrenceException], *, range_from: date, range_to: date
) -> list[EffectiveOccurrence]:
    """Effective occurrences in the inclusive local-date range, including cancelled ones still keyed here."""
    exception_by_date = {item.original_date: item for item in exceptions}
    originals = set(original_occurrence_dates(base, versions, range_from=range_from, range_to=range_to))
    originals |= {item.original_date for item in exceptions if range_from <= item.original_date <= range_to}

    return [
        _build_effective_occurrence(rule_for_date(base, versions, original_date), original_date, exception_by_date.get(original_date))
        for original_date in sorted(originals)
    ]


def _past_moved_still_upcoming(exception: GatheringOccurrenceException, *, today: date, after: Optional[date]) -> bool:
    """Past originals rescheduled onto today or later, still after the exclusive cursor."""
    if exception.kind == OccurrenceExceptionKind.CANCELLED or exception.original_date >= today:
        return False
    if after is not None and exception.original_date <= after:
        return False
    effective_start = exception.start_date if exception.start_date is not None else exception.original_date
    return effective_start >= today


def page_forward_occurrences(
    base: Gathering,
    versions: Sequence[GatheringRuleVersion],
    exceptions: Sequence[GatheringOccurrenceException],
    *,
    after: Optional[date],
    limit: int,
    today: date,
) -> tuple[list[EffectiveOccurrence], Optional[date]]:
    """Forward page of future Regular occurrences by original_date.

    The page starts at `today` (or just after `after`) and also includes past originals that were
    rescheduled onto today or later. `after` is exclusive. Expansion covers at most `limit`
    weeks of the weekly series plus at most `limit` past-moved exceptions. `next_after` is the
    last item's original_date when the page is full; otherwise None.
    """
    cursor_from = after + timedelta(days=1) if after is not None else today
    series_from = max(cursor_from, today)
    range_to = series_from + timedelta(days=7 * limit - 1)
    by_original: dict[date, EffectiveOccurrence] = {
        item.original_date: item for item in expand_occurrences(base, versions, exceptions, range_from=series_from, range_to=range_to)
    }

    past_moved = sorted((item for item in exceptions if _past_moved_still_upcoming(item, today=today, after=after)), key=lambda item: item.original_date)[
        :limit
    ]
    for exception in past_moved:
        moved = expand_occurrences(base, versions, [exception], range_from=exception.original_date, range_to=exception.original_date)
        if moved and not moved[0].is_cancelled:
            by_original[moved[0].original_date] = moved[0]

    page = sorted(by_original.values(), key=lambda item: item.original_date)[:limit]
    next_after = page[-1].original_date if len(page) == limit else None
    return page, next_after


def rules_from_today(base: Gathering, versions: Sequence[GatheringRuleVersion], *, now: datetime) -> list[GatheringRule]:
    """The rule in force today, then every later rule by effective date (ROO-231).

    "Today" is the calendar date in the series-starting arrangement's zone, the same one occurrence paging uses.
    """
    if base.schedule != GatheringSchedule.REGULAR or base.weekday is None:
        raise GatheringRuleError("Only a Regular gathering has dated weekly rules")
    today = local_today(base.time_zone, now)
    in_force = GatheringRule(
        effective_from=None,
        time_zone=base.time_zone,
        weekday=base.weekday,
        start_time=base.start_time,
        format=base.format,
        destination=base.destination,
        online_url=base.online_url,
    )
    later: list[GatheringRule] = []
    for version in _sorted_versions(versions):
        rule = GatheringRule(
            effective_from=version.effective_from,
            time_zone=version.time_zone,
            weekday=version.weekday,
            start_time=version.start_time,
            format=version.format,
            destination=version.destination,
            online_url=version.online_url,
        )
        if version.effective_from <= today:
            in_force = rule
        else:
            later.append(rule)
    return [in_force, *later]


def conflicting_future_rule(versions: Sequence[GatheringRuleVersion], effective_from: date) -> Optional[GatheringRuleVersion]:
    """The earliest existing version that would conflict with a new rule from `effective_from`."""
    for version in _sorted_versions(versions):
        if version.effective_from >= effective_from:
            return version
    return None


def build_rule_version(
    *, effective_from: date, time_zone: str, weekday: str, start_time: time, format: str, destination: Optional[GatheringDestination], online_url: Optional[str]
) -> GatheringRuleVersion:
    """Validate a dated Regular arrangement the same way as a series-starting gathering."""
    gathering = build_gathering(
        schedule="regular",
        time_zone=time_zone,
        weekday=weekday,
        start_date=None,
        start_time=start_time,
        format=format,
        destination=destination,
        online_url=online_url,
    )
    assert gathering.weekday is not None
    return GatheringRuleVersion(
        effective_from=effective_from,
        time_zone=gathering.time_zone,
        weekday=gathering.weekday,
        start_time=gathering.start_time,
        format=gathering.format,
        destination=gathering.destination,
        online_url=gathering.online_url,
    )


def build_override_exception(
    *,
    original_date: date,
    start_date: Optional[date],
    start_time: Optional[time],
    format: Optional[str],
    destination: Optional[GatheringDestination],
    online_url: Optional[str],
    arrangement: Gathering,
) -> GatheringOccurrenceException:
    """Build an override exception; omitted fields keep the arrangement in force on `original_date`."""
    effective_date = start_date if start_date is not None else original_date
    effective_time = start_time if start_time is not None else arrangement.start_time
    if format is not None:
        gathering_format = format
        effective_destination = destination
        effective_online = online_url
    else:
        gathering_format = arrangement.format.value
        effective_destination = destination if destination is not None else arrangement.destination
        effective_online = online_url if online_url is not None else arrangement.online_url

    probe = build_gathering(
        schedule="one_time",
        time_zone=arrangement.time_zone,
        weekday=None,
        start_date=effective_date,
        start_time=effective_time,
        format=gathering_format,
        destination=effective_destination,
        online_url=effective_online,
    )
    return GatheringOccurrenceException(
        original_date=original_date,
        kind=OccurrenceExceptionKind.OVERRIDE,
        start_date=None if start_date is None or start_date == original_date else start_date,
        start_time=None if start_time is None or start_time == arrangement.start_time else start_time,
        format=probe.format if format is not None else None,
        destination=probe.destination if format is not None or destination is not None else None,
        online_url=probe.online_url if format is not None or online_url is not None else None,
    )


def build_cancelled_exception(original_date: date) -> GatheringOccurrenceException:
    return GatheringOccurrenceException(original_date=original_date, kind=OccurrenceExceptionKind.CANCELLED)


def occurrence_matches_rule(base: Gathering, versions: Sequence[GatheringRuleVersion], original_date: date) -> bool:
    """Whether `original_date` is an original occurrence under the dated rules."""
    return original_date in set(original_occurrence_dates(base, versions, range_from=original_date, range_to=original_date))


def next_gathering_start(
    gathering: Gathering,
    versions: Sequence[GatheringRuleVersion],
    exceptions: Sequence[GatheringOccurrenceException],
    *,
    now: datetime,
    lookahead_weeks: int = GATHERING_NEXT_START_LOOKAHEAD_WEEKS,
) -> Optional[GatheringNextStart]:
    """Resolve the next upcoming start of a Gathering at or after `now` (ROO-228).

    - One-time: counts when `starts_at >= now`.
    - Regular: the earliest non-cancelled effective occurrence (dated rules + exceptions applied) whose
      UTC instant falls in `[now, now + lookahead_weeks]`. Non-existent DST spring-forward wall-clock
      times are skipped rather than failing the scan.
    """
    now_utc = now.astimezone(UTC)
    if gathering.schedule == GatheringSchedule.ONE_TIME:
        starts_at = gathering.starts_at()
        if starts_at is None or gathering.start_date is None or starts_at < now_utc:
            return None
        return GatheringNextStart(start_date=gathering.start_date, start_time=gathering.start_time, time_zone=gathering.time_zone, starts_at=starts_at)

    # Pad calendar dates by ±1 day around UTC bounds so any IANA zone (UTC-12 .. UTC+14) is covered.
    lookahead_end = now_utc + timedelta(weeks=lookahead_weeks)
    range_from = now_utc.date() - timedelta(days=1)
    range_to = lookahead_end.date() + timedelta(days=1)

    exception_by_date = {item.original_date: item for item in exceptions}
    originals = set(original_occurrence_dates(gathering, versions, range_from=range_from, range_to=range_to))
    for item in exceptions:
        if range_from <= item.original_date <= range_to:
            originals.add(item.original_date)
        elif item.kind != OccurrenceExceptionKind.CANCELLED and item.start_date is not None and range_from <= item.start_date <= range_to:
            originals.add(item.original_date)

    best: Optional[EffectiveOccurrence] = None
    best_starts_at: Optional[datetime] = None

    for original_date in sorted(originals):
        arrangement = rule_for_date(gathering, versions, original_date)
        exception = exception_by_date.get(original_date)
        if exception is not None and exception.kind == OccurrenceExceptionKind.CANCELLED:
            continue
        try:
            occurrence = _build_effective_occurrence(arrangement, original_date, exception)
        except GatheringRuleError:
            continue

        occ_starts_at = occurrence.starts_at()
        if occ_starts_at is None or occ_starts_at < now_utc or occ_starts_at > lookahead_end:
            continue
        if best_starts_at is None or occ_starts_at < best_starts_at:
            best = occurrence
            best_starts_at = occ_starts_at

    if best is None or best_starts_at is None:
        return None
    return GatheringNextStart(start_date=best.start_date, start_time=best.start_time, time_zone=best.time_zone, starts_at=best_starts_at)
