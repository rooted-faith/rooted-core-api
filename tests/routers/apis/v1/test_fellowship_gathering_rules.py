"""HTTP seam for a Regular gathering's weekly rules from today onward (ROO-231).

Every member read of a Regular gathering carries `gathering.rules`: the rule in force today in the
gathering's zone, then each scheduled later rule. The top-level arrangement stays the series-starting one.
"""

from datetime import UTC, datetime

import pytest

from tests.routers.apis.v1.test_fellowship_gathering_changes import apply_rule
from tests.routers.apis.v1.test_fellowship_gathering_next_start import set_clock
from tests.routers.apis.v1.test_fellowship_gatherings import CHURCH, MEET, dated, gathering_world, weekly
from tests.routers.apis.v1.test_public_fellowship_publications import public_world

# 2026-12-08 12:00 UTC is 20:00 on Tuesday 2026-12-08 in Asia/Taipei.
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

SERIES_START = {
    "effectiveFrom": None,
    "timeZone": "Asia/Taipei",
    "weekday": "friday",
    "startTime": "19:30",
    "format": "in_person",
    "destination": {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei", "mapUrl": None, "coordinates": None},
    "online": None,
}

SATURDAY_HYBRID = {
    "effectiveFrom": "2027-01-02",
    "timeZone": "Asia/Taipei",
    "weekday": "saturday",
    "startTime": "10:00",
    "format": "hybrid",
    "destination": {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei", "mapUrl": None, "coordinates": None},
    "online": MEET,
}


def saturday_hybrid(**overrides) -> dict:
    return {
        "effective_from": "2027-01-02",
        "time_zone": "Asia/Taipei",
        "weekday": "saturday",
        "start_time": "10:00",
        "format": "hybrid",
        "destination": CHURCH,
        "online": MEET,
        **overrides,
    }


@pytest.mark.asyncio
async def test_every_member_read_carries_the_rules_from_today_onward(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    set_clock(world, NOW)
    published = await world.gathering(world.owner, weekly())
    assert published["gathering"]["rules"] == [SERIES_START]

    await apply_rule(world, world.owner, published["id"], **saturday_hybrid())

    detail = await world.read(people["member_a"], published["id"])
    assert detail["gathering"]["rules"] == [SERIES_START, SATURDAY_HYBRID]
    # The top-level arrangement stays the series-starting one.
    assert (detail["gathering"]["weekday"], detail["gathering"]["startTime"]) == ("friday", "19:30")

    listed = await world.feed(people["member_a"], kind="gathering")
    assert listed["items"][0]["gathering"]["rules"] == [SERIES_START, SATURDAY_HYBRID]
    upcoming = await world.feed(people["member_a"], order="next_start")
    assert upcoming["items"][0]["gathering"]["rules"] == [SERIES_START, SATURDAY_HYBRID]

    # Sending the series-starting arrangement back unchanged still edits the text.
    renamed = await world.edit(world.owner, published["id"], title="Renamed", gathering=weekly())
    assert renamed["title"] == "Renamed"
    assert renamed["gathering"]["rules"] == [SERIES_START, SATURDAY_HYBRID]


@pytest.mark.asyncio
async def test_a_rule_taking_effect_today_replaces_the_one_before_it(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    # Both changes were scheduled in October, before either took effect.
    set_clock(world, datetime(2026, 10, 1, 12, 0, tzinfo=UTC))
    event = await world.gathering(world.owner, weekly())
    await apply_rule(world, world.owner, event["id"], **saturday_hybrid(effective_from="2026-11-01", weekday="sunday"))
    await apply_rule(world, world.owner, event["id"], **saturday_hybrid(effective_from="2026-12-08", weekday="tuesday"))
    set_clock(world, NOW)

    rules = (await world.read(people["member_a"], event["id"]))["gathering"]["rules"]

    assert [(rule["effectiveFrom"], rule["weekday"]) for rule in rules] == [("2026-12-08", "tuesday")]


@pytest.mark.asyncio
async def test_today_follows_the_gathering_zone(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    set_clock(world, NOW)
    event = await world.gathering(world.owner, weekly())
    await apply_rule(world, world.owner, event["id"], **saturday_hybrid(effective_from="2026-12-09"))

    # 15:59 UTC is still the 8th in Taipei; 16:00 UTC is already the 9th there (but the 8th in UTC).
    set_clock(world, datetime(2026, 12, 8, 15, 59, tzinfo=UTC))
    before = (await world.read(people["member_a"], event["id"]))["gathering"]["rules"]
    set_clock(world, datetime(2026, 12, 8, 16, 0, tzinfo=UTC))
    after = (await world.read(people["member_a"], event["id"]))["gathering"]["rules"]

    assert [rule["effectiveFrom"] for rule in before] == [None, "2026-12-09"]
    assert [rule["effectiveFrom"] for rule in after] == ["2026-12-09"]


@pytest.mark.asyncio
async def test_one_time_gatherings_and_other_kinds_have_no_rules(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    one_time = await world.gathering(world.owner, dated())
    post = await world.publish(world.owner, kind="post", body="Hello")

    assert one_time["gathering"]["rules"] is None
    assert (await world.read(people["member_a"], one_time["id"]))["gathering"]["rules"] is None
    assert (await world.read(people["member_a"], post["id"]))["gathering"] is None


@pytest.mark.asyncio
async def test_the_public_copy_carries_the_rules_without_join_links(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    set_clock(world, NOW)
    event = await world.gathering(people["owner"], weekly(format="hybrid", online=MEET), visibility="public")
    await apply_rule(world, people["owner"], event["id"], **saturday_hybrid())

    member_rules = (await world.read(people["member_a"], event["id"]))["gathering"]["rules"]
    public_rules = (await world.public_read(event["id"]))["gathering"]["rules"]
    listed_rules = (await world.public_feed())["items"][0]["gathering"]["rules"]

    assert [rule["online"] for rule in member_rules] == [MEET, MEET]
    assert public_rules == [{**rule, "online": None} for rule in member_rules]
    assert listed_rules == public_rules
