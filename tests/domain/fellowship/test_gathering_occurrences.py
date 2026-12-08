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
    next_gathering_start,
    original_occurrence_dates,
    page_forward_occurrences,
    rule_for_date,
    rules_from_today,
)
from portal.domain.fellowship.gatherings import GatheringRuleError
from tests.domain.fellowship.test_gatherings import CHURCH, one_time, regular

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


# --- Next start resolution (ROO-228) -------------------------------------------------------


def test_next_start_for_one_time_includes_now_or_later_and_excludes_past() -> None:
    event = one_time(time_zone="Asia/Taipei", start_date=date(2026, 12, 12), start_time=time(19, 30))
    starts_at = datetime(2026, 12, 12, 11, 30, tzinfo=UTC)

    exact = next_gathering_start(event, [], [], now=starts_at)
    assert exact is not None
    assert (exact.start_date, exact.start_time, exact.time_zone, exact.starts_at) == (date(2026, 12, 12), time(19, 30), "Asia/Taipei", starts_at)

    assert next_gathering_start(event, [], [], now=datetime(2026, 12, 12, 11, 30, 1, tzinfo=UTC)) is None


def test_next_start_for_regular_skips_past_same_day_and_cancelled_occurrences() -> None:
    base = regular(time_zone="Asia/Taipei", weekday="friday", start_time=time(19, 30))
    # 2026-12-04 19:30 Asia/Taipei = 2026-12-04 11:30 UTC; now is 12:00 UTC (already started).
    # 2026-12-11 is cancelled, so next start is 2026-12-18.
    cancelled = build_cancelled_exception(date(2026, 12, 11))

    result = next_gathering_start(base, [], [cancelled], now=datetime(2026, 12, 4, 12, 0, tzinfo=UTC))

    assert result is not None
    assert (result.start_date, result.start_time, result.time_zone, result.starts_at) == (
        date(2026, 12, 18),
        time(19, 30),
        "Asia/Taipei",
        datetime(2026, 12, 18, 11, 30, tzinfo=UTC),
    )


def test_next_start_excludes_regular_when_all_occurrences_in_lookahead_are_cancelled() -> None:
    base = regular(time_zone="Asia/Taipei", weekday="friday", start_time=time(19, 30))
    now = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    cancelled = [build_cancelled_exception(day) for day in original_occurrence_dates(base, [], range_from=date(2026, 12, 1), range_to=date(2026, 12, 31))]

    assert next_gathering_start(base, [], cancelled, now=now, lookahead_weeks=4) is None


def test_next_start_uses_rescheduled_exception_and_picks_earliest_effective_instant() -> None:
    base = regular(time_zone="Asia/Taipei", weekday="friday", start_time=time(19, 30))
    now = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    # Move 2026-12-11 past 2026-12-18 to 2026-12-19: the earlier effective occurrence is 2026-12-18.
    moved_later = build_override_exception(
        original_date=date(2026, 12, 11),
        start_date=date(2026, 12, 19),
        start_time=time(10, 0),
        format=None,
        destination=None,
        online_url=None,
        arrangement=base,
    )
    later_result = next_gathering_start(base, [], [moved_later], now=now)
    assert later_result is not None and later_result.start_date == date(2026, 12, 18)

    # Past original (2026-12-04) rescheduled forward onto 2026-12-09 beats 2026-12-11.
    past_moved = build_override_exception(
        original_date=date(2026, 12, 4), start_date=date(2026, 12, 9), start_time=time(18, 0), format=None, destination=None, online_url=None, arrangement=base
    )
    past_result = next_gathering_start(base, [], [past_moved], now=now)
    assert past_result is not None
    assert (past_result.start_date, past_result.start_time, past_result.starts_at) == (date(2026, 12, 9), time(18, 0), datetime(2026, 12, 9, 10, 0, tzinfo=UTC))


def test_next_start_follows_dated_rule_version_and_daylight_saving() -> None:
    base = regular(time_zone="America/New_York", weekday="sunday", start_time=time(10, 0))
    # US spring forward 2027-03-14: 10:00 EDT is 14:00 UTC (vs 15:00 UTC in EST).
    before_spring = next_gathering_start(base, [], [], now=datetime(2027, 3, 7, 15, 0, 1, tzinfo=UTC))
    assert before_spring is not None
    assert (before_spring.start_date, before_spring.start_time, before_spring.time_zone, before_spring.starts_at) == (
        date(2027, 3, 14),
        time(10, 0),
        "America/New_York",
        datetime(2027, 3, 14, 14, 0, tzinfo=UTC),
    )

    # A dated rule version changes weekday, time, and time zone.
    versions = [friday_version(date(2027, 3, 10), time_zone="Asia/Taipei", weekday="saturday", start_time=time(9, 0))]
    changed = next_gathering_start(base, versions, [], now=datetime(2027, 3, 10, 0, 0, tzinfo=UTC))
    assert changed is not None
    assert (changed.start_date, changed.start_time, changed.time_zone, changed.starts_at) == (
        date(2027, 3, 13),
        time(9, 0),
        "Asia/Taipei",
        datetime(2027, 3, 13, 1, 0, tzinfo=UTC),
    )


def test_next_start_skips_nonexistent_dst_gap_occurrence_without_failing() -> None:
    # 2027-03-14 02:30 does not exist in America/New_York; next valid occurrence is 2027-03-21 02:30 EDT (06:30 UTC).
    base = regular(time_zone="America/New_York", weekday="sunday", start_time=time(2, 30))
    result = next_gathering_start(base, [], [], now=datetime(2027, 3, 8, 0, 0, tzinfo=UTC))

    assert result is not None
    assert (result.start_date, result.start_time, result.starts_at) == (date(2027, 3, 21), time(2, 30), datetime(2027, 3, 21, 6, 30, tzinfo=UTC))


# --- Rules from today onward (ROO-231) ----------------------------------------------------

# 2026-12-08 12:00 UTC is 2026-12-08 20:00 in Asia/Taipei.
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _summary(rules) -> list[tuple]:
    return [(rule.effective_from, rule.weekday, rule.start_time) for rule in rules]


def test_without_versions_the_series_starting_arrangement_is_the_only_rule() -> None:
    rules = rules_from_today(regular(), [], now=NOW)

    assert len(rules) == 1
    only = rules[0]
    assert (only.effective_from, only.time_zone, only.weekday, only.start_time, only.format, only.destination, only.online_url) == (
        None,
        "Asia/Taipei",
        Weekday.FRIDAY,
        time(19, 30),
        GatheringFormat.IN_PERSON,
        CHURCH,
        None,
    )


def test_a_future_rule_follows_the_rule_in_force() -> None:
    versions = [friday_version(date(2027, 1, 2), weekday="saturday", start_time=time(10, 0), format="hybrid", online_url="https://meet.example.com/abc")]

    rules = rules_from_today(regular(), versions, now=NOW)

    assert _summary(rules) == [(None, Weekday.FRIDAY, time(19, 30)), (date(2027, 1, 2), Weekday.SATURDAY, time(10, 0))]
    assert (rules[1].format, rules[1].online_url) == (GatheringFormat.HYBRID, "https://meet.example.com/abc")


def test_a_rule_taking_effect_today_is_in_force_and_drops_the_earlier_one() -> None:
    versions = [friday_version(date(2026, 12, 8), weekday="tuesday", start_time=time(20, 0))]

    assert _summary(rules_from_today(regular(), versions, now=NOW)) == [(date(2026, 12, 8), Weekday.TUESDAY, time(20, 0))]


def test_past_rules_superseded_by_a_later_one_are_left_out() -> None:
    versions = [
        friday_version(date(2027, 2, 1), weekday="monday"),
        friday_version(date(2026, 10, 1), weekday="wednesday"),
        friday_version(date(2026, 11, 1), weekday="thursday"),
    ]

    assert _summary(rules_from_today(regular(), versions, now=NOW)) == [
        (date(2026, 11, 1), Weekday.THURSDAY, time(19, 30)),
        (date(2027, 2, 1), Weekday.MONDAY, time(19, 30)),
    ]


def test_today_is_the_gathering_calendar_date_not_the_utc_date() -> None:
    versions = [friday_version(date(2026, 12, 9), weekday="wednesday")]
    # 2026-12-08 15:59 UTC is 23:59 on the 8th in Taipei: the rule from the 9th is still ahead.
    before_midnight = rules_from_today(regular(), versions, now=datetime(2026, 12, 8, 15, 59, tzinfo=UTC))
    # 2026-12-08 16:00 UTC is already the 9th in Taipei, though still the 8th in UTC.
    after_midnight = rules_from_today(regular(), versions, now=datetime(2026, 12, 8, 16, 0, tzinfo=UTC))

    assert _summary(before_midnight) == [(None, Weekday.FRIDAY, time(19, 30)), (date(2026, 12, 9), Weekday.WEDNESDAY, time(19, 30))]
    assert _summary(after_midnight) == [(date(2026, 12, 9), Weekday.WEDNESDAY, time(19, 30))]


def test_only_a_regular_gathering_has_rules() -> None:
    with pytest.raises(GatheringRuleError):
        rules_from_today(one_time(), [], now=NOW)
