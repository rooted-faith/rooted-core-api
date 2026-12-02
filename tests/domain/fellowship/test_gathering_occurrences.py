"""Dated rule versions and occurrence exceptions for Regular gatherings (ROO-137)."""

from datetime import UTC, date, datetime, time

import pytest

from portal.domain.fellowship.constants import GatheringFormat, OccurrenceExceptionKind, Weekday
from portal.domain.fellowship.entities import EffectiveOccurrence, GatheringDestination, GatheringOccurrenceException, GatheringRuleVersion
from portal.domain.fellowship.gathering_occurrences import (
    build_cancelled_exception,
    build_override_exception,
    build_rule_version,
    conflicting_future_rule,
    expand_occurrences,
    original_occurrence_dates,
    page_forward_occurrences,
    rule_for_date,
)
from portal.domain.fellowship.gatherings import GatheringRuleError
from tests.domain.fellowship.test_gatherings import CHURCH, regular

HALL = GatheringDestination(name="Hall", address="2 Side St")


def friday_version(effective_from: date, **overrides) -> GatheringRuleVersion:
    values = {
        "effective_from": effective_from,
        "time_zone": "Asia/Taipei",
        "weekday": "friday",
        "start_time": time(19, 30),
        "format": "in_person",
        "destination": CHURCH,
        "online_url": None,
    }
    return build_rule_version(**{**values, **overrides})


def test_original_occurrence_dates_follow_the_weekday_in_the_gathering_calendar() -> None:
    base = regular()
    dates = original_occurrence_dates(base, [], range_from=date(2026, 12, 1), range_to=date(2026, 12, 31))

    assert dates == [date(2026, 12, 4), date(2026, 12, 11), date(2026, 12, 18), date(2026, 12, 25)]


def test_a_dated_rule_preserves_earlier_occurrences_and_changes_from_the_effective_date() -> None:
    base = regular()
    versions = [friday_version(date(2027, 1, 1), weekday="saturday", start_time=time(10, 0))]

    before = original_occurrence_dates(base, versions, range_from=date(2026, 12, 1), range_to=date(2026, 12, 31))
    after = original_occurrence_dates(base, versions, range_from=date(2027, 1, 1), range_to=date(2027, 1, 31))

    assert before == [date(2026, 12, 4), date(2026, 12, 11), date(2026, 12, 18), date(2026, 12, 25)]
    assert after == [date(2027, 1, 2), date(2027, 1, 9), date(2027, 1, 16), date(2027, 1, 23), date(2027, 1, 30)]
    assert rule_for_date(base, versions, date(2026, 12, 25)).weekday == Weekday.FRIDAY
    assert rule_for_date(base, versions, date(2027, 1, 1)).weekday == Weekday.SATURDAY
    assert rule_for_date(base, versions, date(2027, 1, 1)).start_time == time(10, 0)


def test_rescheduling_keeps_the_original_occurrence_identity() -> None:
    base = regular()
    original = date(2026, 12, 11)
    exception = build_override_exception(
        original_date=original, start_date=date(2026, 12, 12), start_time=time(18, 0), format=None, destination=None, online_url=None, arrangement=base
    )

    occurrences = expand_occurrences(base, [], [exception], range_from=date(2026, 12, 1), range_to=date(2026, 12, 18))
    moved = next(item for item in occurrences if item.original_date == original)

    assert moved.original_date == original
    assert moved.start_date == date(2026, 12, 12)
    assert moved.start_time == time(18, 0)
    assert moved.has_exception is True
    assert moved.is_cancelled is False
    assert moved.starts_at() == datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def test_cancellation_and_restoration_are_explicit() -> None:
    base = regular()
    original = date(2026, 12, 11)
    cancelled = build_cancelled_exception(original)

    occurrences = expand_occurrences(base, [], [cancelled], range_from=original, range_to=original)
    assert occurrences == [
        EffectiveOccurrence(
            original_date=original,
            start_date=original,
            start_time=time(19, 30),
            time_zone="Asia/Taipei",
            format=GatheringFormat.IN_PERSON,
            destination=CHURCH,
            online_url=None,
            is_cancelled=True,
            has_exception=True,
        )
    ]
    assert occurrences[0].starts_at() is None

    restored = expand_occurrences(base, [], [], range_from=original, range_to=original)
    assert restored[0].is_cancelled is False and restored[0].has_exception is False


def test_exceptions_survive_a_later_rule_change_and_remain_listed() -> None:
    base = regular()
    original = date(2027, 1, 8)  # Friday under the base rule before the Saturday change
    exception = GatheringOccurrenceException(original_date=original, kind=OccurrenceExceptionKind.CANCELLED)
    versions = [friday_version(date(2027, 1, 1), weekday="saturday")]

    # After the weekday change, 2027-01-08 is no longer a Saturday original, but the exception still expands.
    occurrences = expand_occurrences(base, versions, [exception], range_from=date(2027, 1, 1), range_to=date(2027, 1, 31))
    preserved = [item for item in occurrences if item.original_date == original]

    assert len(preserved) == 1
    assert preserved[0].is_cancelled is True
    assert date(2027, 1, 9) in {item.original_date for item in occurrences if not item.has_exception}


def test_conflicting_future_rules_are_detected() -> None:
    existing = [friday_version(date(2027, 2, 1)), friday_version(date(2027, 3, 1), weekday="sunday")]

    assert conflicting_future_rule(existing, date(2027, 2, 1)).effective_from == date(2027, 2, 1)
    assert conflicting_future_rule(existing, date(2027, 1, 15)).effective_from == date(2027, 2, 1)
    assert conflicting_future_rule(existing, date(2027, 3, 15)) is None


def test_local_wall_clock_times_follow_daylight_saving_across_occurrence_weeks() -> None:
    base = regular(time_zone="America/New_York", weekday="sunday", start_time=time(10, 0))
    # US spring forward 2027-03-14; fall back 2027-11-07.
    summer = expand_occurrences(base, [], [], range_from=date(2027, 7, 4), range_to=date(2027, 7, 4))[0]
    winter = expand_occurrences(base, [], [], range_from=date(2027, 1, 10), range_to=date(2027, 1, 10))[0]

    assert summer.starts_at() == datetime(2027, 7, 4, 14, 0, tzinfo=UTC)
    assert winter.starts_at() == datetime(2027, 1, 10, 15, 0, tzinfo=UTC)


def test_a_skipped_local_time_on_an_occurrence_date_is_refused() -> None:
    base = regular(time_zone="America/New_York", weekday="sunday", start_time=time(2, 30))

    with pytest.raises(GatheringRuleError, match="does not exist"):
        expand_occurrences(base, [], [], range_from=date(2027, 3, 14), range_to=date(2027, 3, 14))


def test_format_and_destination_override_exposes_effective_link_fields() -> None:
    base = regular()
    exception = build_override_exception(
        original_date=date(2026, 12, 11),
        start_date=None,
        start_time=None,
        format="hybrid",
        destination=HALL,
        online_url="https://meet.example.com/moved",
        arrangement=base,
    )

    occurrence = expand_occurrences(base, [], [exception], range_from=date(2026, 12, 11), range_to=date(2026, 12, 11))[0]

    assert occurrence.format == GatheringFormat.HYBRID
    assert occurrence.destination == HALL
    assert occurrence.online_url == "https://meet.example.com/moved"


def test_page_forward_starts_today_and_returns_next_after_when_full() -> None:
    base = regular()
    today = date(2026, 12, 1)

    page, next_after = page_forward_occurrences(base, [], [], after=None, limit=2, today=today)

    assert [item.original_date for item in page] == [date(2026, 12, 4), date(2026, 12, 11)]
    assert next_after == date(2026, 12, 11)


def test_page_forward_after_is_exclusive_and_matches_a_larger_page() -> None:
    base = regular()
    today = date(2026, 12, 1)

    first, next_after = page_forward_occurrences(base, [], [], after=None, limit=2, today=today)
    second, _ = page_forward_occurrences(base, [], [], after=next_after, limit=2, today=today)
    larger, _ = page_forward_occurrences(base, [], [], after=None, limit=4, today=today)

    assert [item.original_date for item in first + second] == [item.original_date for item in larger]


def test_page_forward_includes_a_past_original_moved_onto_today_or_later() -> None:
    base = regular()
    today = date(2026, 12, 4)
    exception = build_override_exception(
        original_date=date(2026, 11, 27), start_date=date(2026, 12, 5), start_time=None, format=None, destination=None, online_url=None, arrangement=base
    )

    page, _ = page_forward_occurrences(base, [], [exception], after=None, limit=3, today=today)

    assert [item.original_date for item in page] == [date(2026, 11, 27), date(2026, 12, 4), date(2026, 12, 11)]
    assert page[0].start_date == date(2026, 12, 5)


def test_page_forward_keeps_cancelled_future_occurrences() -> None:
    base = regular()
    today = date(2026, 12, 1)
    cancelled = build_cancelled_exception(date(2026, 12, 4))

    page, _ = page_forward_occurrences(base, [], [cancelled], after=None, limit=2, today=today)

    assert page[0].original_date == date(2026, 12, 4)
    assert page[0].is_cancelled is True


def test_page_forward_applies_dated_rules_across_page_boundaries() -> None:
    base = regular()
    today = date(2026, 12, 1)
    versions = [friday_version(date(2026, 12, 18), weekday="saturday", start_time=time(10, 0))]

    first, next_after = page_forward_occurrences(base, versions, [], after=None, limit=3, today=today)
    second, _ = page_forward_occurrences(base, versions, [], after=next_after, limit=2, today=today)
    larger, _ = page_forward_occurrences(base, versions, [], after=None, limit=5, today=today)

    assert [item.original_date for item in first] == [date(2026, 12, 4), date(2026, 12, 11), date(2026, 12, 19)]
    assert first[2].start_time == time(10, 0)
    assert [item.original_date for item in first + second] == [item.original_date for item in larger]


def test_page_forward_carries_overflow_past_moved_onto_later_pages() -> None:
    base = regular()
    today = date(2026, 12, 4)
    exceptions = [
        build_override_exception(
            original_date=date(2026, 11, 6), start_date=date(2026, 12, 5), start_time=None, format=None, destination=None, online_url=None, arrangement=base
        ),
        build_override_exception(
            original_date=date(2026, 11, 13), start_date=date(2026, 12, 6), start_time=None, format=None, destination=None, online_url=None, arrangement=base
        ),
        build_override_exception(
            original_date=date(2026, 11, 20), start_date=date(2026, 12, 7), start_time=None, format=None, destination=None, online_url=None, arrangement=base
        ),
    ]

    first, next_after = page_forward_occurrences(base, [], exceptions, after=None, limit=2, today=today)
    second, _ = page_forward_occurrences(base, [], exceptions, after=next_after, limit=2, today=today)
    larger, _ = page_forward_occurrences(base, [], exceptions, after=None, limit=4, today=today)

    assert [item.original_date for item in first] == [date(2026, 11, 6), date(2026, 11, 13)]
    assert [item.original_date for item in first + second] == [item.original_date for item in larger]
    assert date(2026, 11, 20) in {item.original_date for item in second}
