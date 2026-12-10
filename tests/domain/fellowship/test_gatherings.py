"""Gathering arrangement rules (ROO-135): schedules in the gathering's own IANA time zone, and truthful locations."""

from datetime import UTC, date, datetime, time

import pytest

from portal.domain.fellowship.constants import GatheringDestinationMode, GatheringFormat, GatheringSchedule, Weekday
from portal.domain.fellowship.entities import GatheringCoordinates, GatheringDestination
from portal.domain.fellowship.gatherings import GatheringRuleError, build_gathering, parse_destination_mode

CHURCH = GatheringDestination(name="Grace Church", address="1 Main St, Taipei")


def one_time(*, time_zone="Asia/Taipei", start_date=date(2026, 12, 24), start_time=time(19, 0), **overrides):
    values = {
        "schedule": "one_time",
        "time_zone": time_zone,
        "weekday": None,
        "start_date": start_date,
        "start_time": start_time,
        "format": "in_person",
        "destination": CHURCH,
        "online_url": None,
    }
    return build_gathering(**{**values, **overrides})


def regular(**overrides):
    values = {
        "schedule": "regular",
        "time_zone": "Asia/Taipei",
        "weekday": "friday",
        "start_date": None,
        "start_time": time(19, 30),
        "format": "in_person",
        "destination": CHURCH,
        "online_url": None,
    }
    return build_gathering(**{**values, **overrides})


def test_a_regular_gathering_keeps_its_local_weekday_and_time_and_has_no_start_instant() -> None:
    gathering = regular()

    assert (gathering.schedule, gathering.weekday, gathering.start_time, gathering.time_zone) == (
        GatheringSchedule.REGULAR,
        Weekday.FRIDAY,
        time(19, 30),
        "Asia/Taipei",
    )
    assert gathering.start_date is None
    assert gathering.starts_at() is None


def test_a_one_time_gathering_starts_at_its_local_time_in_its_own_zone() -> None:
    assert one_time().starts_at() == datetime(2026, 12, 24, 11, 0, tzinfo=UTC)


def test_the_same_local_time_follows_daylight_saving_in_the_gathering_zone() -> None:
    summer = one_time(time_zone="America/New_York", start_date=date(2027, 7, 4), start_time=time(10, 0))
    winter = one_time(time_zone="America/New_York", start_date=date(2027, 1, 10), start_time=time(10, 0))

    assert summer.starts_at() == datetime(2027, 7, 4, 14, 0, tzinfo=UTC)
    assert winter.starts_at() == datetime(2027, 1, 10, 15, 0, tzinfo=UTC)


def test_a_local_time_skipped_by_daylight_saving_is_refused() -> None:
    with pytest.raises(GatheringRuleError, match="does not exist"):
        one_time(time_zone="America/New_York", start_date=date(2027, 3, 14), start_time=time(2, 30))


def test_a_repeated_local_time_at_the_end_of_daylight_saving_means_the_first_one() -> None:
    gathering = one_time(time_zone="America/New_York", start_date=date(2027, 11, 7), start_time=time(1, 30))

    assert gathering.starts_at() == datetime(2027, 11, 7, 5, 30, tzinfo=UTC)


@pytest.mark.parametrize("time_zone", ["", "Mars/Olympus", "localtime", "../etc/passwd", "+08:00"])
def test_only_iana_time_zone_names_are_accepted(time_zone) -> None:
    with pytest.raises(GatheringRuleError, match="IANA"):
        one_time(time_zone=time_zone)


def test_times_are_whole_minutes() -> None:
    with pytest.raises(GatheringRuleError, match="minute"):
        regular(start_time=time(19, 30, 15))


def test_each_schedule_takes_only_its_own_date_fields() -> None:
    with pytest.raises(GatheringRuleError, match="weekday"):
        regular(weekday=None)
    with pytest.raises(GatheringRuleError, match="date"):
        regular(start_date=date(2026, 12, 24))
    with pytest.raises(GatheringRuleError, match="date"):
        one_time(start_date=None)
    with pytest.raises(GatheringRuleError, match="weekday"):
        one_time(weekday="friday")
    with pytest.raises(GatheringRuleError, match="weekday"):
        regular(weekday="funday")
    with pytest.raises(GatheringRuleError, match="schedule"):
        regular(schedule="monthly")


def test_formats_need_exactly_their_own_location_parts() -> None:
    online = regular(format="online", destination=None, online_url="https://meet.example.com/abc")
    hybrid = regular(format="hybrid", online_url="https://meet.example.com/abc")

    assert (online.format, online.destination, online.online_url) == (GatheringFormat.ONLINE, None, "https://meet.example.com/abc")
    assert (hybrid.destination, hybrid.online_url) == (CHURCH, "https://meet.example.com/abc")
    with pytest.raises(GatheringRuleError, match="destination"):
        regular(destination=None)
    with pytest.raises(GatheringRuleError, match="link"):
        regular(online_url="https://meet.example.com/abc")
    with pytest.raises(GatheringRuleError, match="link"):
        regular(format="online", destination=None)
    with pytest.raises(GatheringRuleError, match="destination"):
        regular(format="online", online_url="https://meet.example.com/abc")
    with pytest.raises(GatheringRuleError, match="destination"):
        regular(format="hybrid", destination=None, online_url="https://meet.example.com/abc")
    with pytest.raises(GatheringRuleError, match="format"):
        regular(format="radio")


@pytest.mark.parametrize("url", ["ftp://files.example.com", "javascript:alert(1)", "meet.example.com/abc", "https://", "https://exa mple.com"])
def test_join_links_are_web_addresses(url) -> None:
    with pytest.raises(GatheringRuleError, match="link"):
        regular(format="online", destination=None, online_url=url)


def test_coordinates_are_kept_only_when_given_and_never_invented() -> None:
    pinned = GatheringDestination(name=None, address="1 Main St, Taipei", coordinates=GatheringCoordinates(latitude=25.033, longitude=121.5654))

    assert regular().destination.coordinates is None
    assert regular(destination=pinned).destination.coordinates == GatheringCoordinates(latitude=25.033, longitude=121.5654)


def test_blank_destination_text_is_trimmed_and_an_empty_address_is_refused() -> None:
    trimmed = regular(destination=GatheringDestination(name="  ", address="  1 Main St  "))

    assert (trimmed.destination.name, trimmed.destination.address) == (None, "1 Main St")
    with pytest.raises(GatheringRuleError, match="address"):
        regular(destination=GatheringDestination(name="Hall", address="   "))


# --- Address or map-link destinations (ROO-236) -------------------------------------------

APPLE_LINK = "https://maps.apple.com/place?place-id=I7C250D2CDCB364A&name=Grace%20Church"
LINKED = GatheringDestination(mode=GatheringDestinationMode.LINK, name="Grace Church, room 3F", map_url=APPLE_LINK)


def test_an_address_destination_is_the_default_mode() -> None:
    assert regular().destination == GatheringDestination(mode=GatheringDestinationMode.ADDRESS, name="Grace Church", address="1 Main St, Taipei")


def test_a_map_link_destination_keeps_its_name_and_original_link_without_an_address() -> None:
    linked = regular(destination=GatheringDestination(mode=GatheringDestinationMode.LINK, name="  Grace Church, room 3F ", map_url=f"  {APPLE_LINK} "))

    assert linked.destination == GatheringDestination(mode=GatheringDestinationMode.LINK, name="Grace Church, room 3F", map_url=APPLE_LINK)
    assert (linked.destination.address, linked.destination.coordinates) == (None, None)


def test_a_hybrid_gathering_carries_a_map_link_and_a_separate_join_link() -> None:
    hybrid = one_time(format="hybrid", destination=LINKED, online_url="https://meet.example.com/abc")

    assert (hybrid.destination.map_url, hybrid.online_url) == (APPLE_LINK, "https://meet.example.com/abc")


def test_an_online_gathering_refuses_a_map_link_destination_too() -> None:
    with pytest.raises(GatheringRuleError, match="destination"):
        regular(format="online", destination=LINKED, online_url="https://meet.example.com/abc")


@pytest.mark.parametrize(
    ("destination", "message"),
    [
        (GatheringDestination(mode=GatheringDestinationMode.LINK, name="   ", map_url=APPLE_LINK), "name"),
        (GatheringDestination(mode=GatheringDestinationMode.LINK, name="Hall", map_url="  "), "map link"),
        (GatheringDestination(mode=GatheringDestinationMode.LINK, name="Hall", map_url="https://example.com/maps"), "map link"),
        (GatheringDestination(mode=GatheringDestinationMode.LINK, name="Hall", map_url=APPLE_LINK, address="1 Main St"), "address"),
        (
            GatheringDestination(
                mode=GatheringDestinationMode.LINK, name="Hall", map_url=APPLE_LINK, coordinates=GatheringCoordinates(latitude=25.0, longitude=121.0)
            ),
            "coordinates",
        ),
        (GatheringDestination(mode=GatheringDestinationMode.ADDRESS, address="1 Main St", map_url=APPLE_LINK), "map link"),
        (GatheringDestination(mode=GatheringDestinationMode.ADDRESS, name="Hall", map_url=APPLE_LINK), "map link"),
    ],
)
def test_each_mode_needs_its_own_fields_and_refuses_the_other_modes(destination, message) -> None:
    with pytest.raises(GatheringRuleError, match=message):
        regular(destination=destination)


def test_blank_fields_of_the_other_mode_are_dropped_rather_than_kept() -> None:
    address = regular(destination=GatheringDestination(mode=GatheringDestinationMode.ADDRESS, address="1 Main St", map_url="   "))
    linked = regular(destination=GatheringDestination(mode=GatheringDestinationMode.LINK, name="Hall", address="  ", map_url=APPLE_LINK))

    assert address.destination.map_url is None
    assert linked.destination.address is None


@pytest.mark.parametrize(
    ("mode", "expected"), [(None, GatheringDestinationMode.ADDRESS), ("address", GatheringDestinationMode.ADDRESS), ("link", GatheringDestinationMode.LINK)]
)
def test_a_missing_mode_means_address_for_existing_clients(mode, expected) -> None:
    assert parse_destination_mode(mode) == expected


@pytest.mark.parametrize("mode", ["", "Link", "map", "coordinates"])
def test_unknown_destination_modes_are_refused(mode) -> None:
    with pytest.raises(GatheringRuleError, match="destination.mode"):
        parse_destination_mode(mode)
