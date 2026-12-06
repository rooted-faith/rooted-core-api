"""HTTP seam for listing Gatherings by their next start instant (ROO-228).

Verifies `GET /publications?order=next_start` across One-time and Regular gatherings, dated rules,
occurrence exceptions, daylight saving transitions, deterministic tie-breaking, list filters,
pagination, hidden/withdrawn visibility, and archived Group audiences.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import GATHERING_NEXT_START_LOOKAHEAD_WEEKS, FellowshipErrorCode
from portal.domain.fellowship.gathering_occurrences import original_occurrence_dates
from tests.routers.apis.v1.test_fellowship_gathering_changes import apply_occurrence, apply_rule
from tests.routers.apis.v1.test_fellowship_gatherings import CHURCH, dated, gathering_world, weekly
from tests.routers.apis.v1.test_fellowship_groups import expect_error


def set_clock(world, instant: datetime) -> None:
    """Pin the publication service clock for deterministic `next_start` evaluation."""
    ticks = iter(range(10_000))
    world.publication_service._clock = lambda: instant + timedelta(microseconds=next(ticks))


@pytest.mark.asyncio
async def test_next_start_orders_upcoming_gatherings_by_utc_instant_and_excludes_past(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    # Wednesday 2026-12-09 00:00 UTC.
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    set_clock(world, now)

    # Publish in reverse chronological order relative to their next start so publish order differs.
    past = await world.gathering(world.owner, dated(start_date="2026-12-08", start_time="19:00", time_zone="Asia/Taipei"), title="Past")
    far_one_time = await world.gathering(world.owner, dated(start_date="2026-12-20", start_time="10:00", time_zone="Asia/Taipei"), title="Far")
    # Regular Fridays 19:30 Asia/Taipei -> next is 2026-12-11 11:30 UTC.
    regular_taipei = await world.gathering(world.owner, weekly(weekday="friday", start_time="19:30", time_zone="Asia/Taipei"), title="Taipei Fri")
    # Regular Fridays 10:00 America/New_York (EST, UTC-5) -> next is 2026-12-11 15:00 UTC (after Taipei Fri).
    regular_ny = await world.gathering(world.owner, weekly(weekday="friday", start_time="10:00", time_zone="America/New_York"), title="NY Fri")
    # One-time starting at exact `now` (2026-12-09 08:00 Asia/Taipei == 2026-12-09 00:00 UTC) -> included first.
    exact_now = await world.gathering(
        world.owner, dated(start_date="2026-12-09", start_time="08:00", time_zone="Asia/Taipei"), title="Starting now", groups=[group_a]
    )
    # Non-gathering post should never appear when order=next_start (even when kind is omitted).
    await world.publish(world.owner, kind="post", body="Not a gathering")

    # Reset clock to exact `now` for the read (publishing advanced by a few microseconds).
    world.publication_service._clock = lambda: now

    page = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in page["items"]] == [exact_now["id"], regular_taipei["id"], regular_ny["id"], far_one_time["id"]]
    assert past["id"] not in {item["id"] for item in page["items"]}
    assert (page["total"], page["totalPages"]) == (4, 1)

    assert page["items"][0]["gathering"]["nextStart"] == {
        "startDate": "2026-12-09",
        "startTime": "08:00",
        "timeZone": "Asia/Taipei",
        "startsAt": "2026-12-09T00:00:00Z",
    }
    assert page["items"][1]["gathering"]["nextStart"] == {
        "startDate": "2026-12-11",
        "startTime": "19:30",
        "timeZone": "Asia/Taipei",
        "startsAt": "2026-12-11T11:30:00Z",
    }
    assert page["items"][2]["gathering"]["nextStart"] == {
        "startDate": "2026-12-11",
        "startTime": "10:00",
        "timeZone": "America/New_York",
        "startsAt": "2026-12-11T15:00:00Z",
    }

    # Publish-order list leaves nextStart null.
    publish_order = await world.feed(people["member_a"], kind="gathering", order="published")
    assert all(item["gathering"]["nextStart"] is None for item in publish_order["items"])


@pytest.mark.asyncio
async def test_ties_on_next_start_instant_are_broken_deterministically(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    set_clock(world, now)

    # Both start at 2026-12-11 11:30 UTC (one Regular in Taipei, one One-time in UTC).
    first = await world.gathering(world.owner, weekly(weekday="friday", start_time="19:30", time_zone="Asia/Taipei"), title="First")
    second = await world.gathering(world.owner, dated(start_date="2026-12-11", start_time="11:30", time_zone="UTC"), title="Second")

    assert await world.feed_ids(people["member_a"], kind="gathering", order="next_start") == [first["id"], second["id"]]
    # Repeated reads keep the exact same order.
    assert await world.feed_ids(people["member_a"], kind="gathering", order="next_start") == [first["id"], second["id"]]


@pytest.mark.asyncio
async def test_exceptions_moving_an_occurrence_across_another_gathering_change_the_order(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    set_clock(world, now)

    # Friday 2026-12-11 19:30 Taipei (11:30 UTC) vs Thursday 2026-12-10 19:00 Taipei (11:00 UTC).
    regular = await world.gathering(world.owner, weekly(weekday="friday", start_time="19:30", time_zone="Asia/Taipei"), title="Regular")
    thursday = await world.gathering(world.owner, dated(start_date="2026-12-10", start_time="19:00", time_zone="Asia/Taipei"), title="Thursday")

    assert await world.feed_ids(people["member_a"], order="next_start") == [thursday["id"], regular["id"]]

    # Reschedule Friday 12-11 earlier to Wednesday 12-09 20:00 -> Regular overtakes Thursday.
    await apply_occurrence(world, world.owner, regular["id"], original_date="2026-12-11", action="reschedule", start_date="2026-12-09", start_time="20:00")
    moved_earlier = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in moved_earlier["items"]] == [regular["id"], thursday["id"]]
    assert moved_earlier["items"][0]["gathering"]["nextStart"] == {
        "startDate": "2026-12-09",
        "startTime": "20:00",
        "timeZone": "Asia/Taipei",
        "startsAt": "2026-12-09T12:00:00Z",
    }

    # Cancel 12-11 instead -> next effective occurrence is Friday 12-18, falling back behind Thursday.
    await apply_occurrence(world, world.owner, regular["id"], original_date="2026-12-11", action="cancel")
    cancelled = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in cancelled["items"]] == [thursday["id"], regular["id"]]
    assert cancelled["items"][1]["gathering"]["nextStart"]["startDate"] == "2026-12-18"

    # Reschedule a past original (Friday 2026-12-04) forward onto Thursday 2026-12-10 10:00 -> overtakes Thursday 19:00.
    await apply_occurrence(world, world.owner, regular["id"], original_date="2026-12-04", action="reschedule", start_date="2026-12-10", start_time="10:00")
    past_moved = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in past_moved["items"]] == [regular["id"], thursday["id"]]
    assert past_moved["items"][0]["gathering"]["nextStart"] == {
        "startDate": "2026-12-10",
        "startTime": "10:00",
        "timeZone": "Asia/Taipei",
        "startsAt": "2026-12-10T02:00:00Z",
    }


@pytest.mark.asyncio
async def test_dated_rule_change_updates_next_start_and_all_cancelled_within_lookahead_is_excluded(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    set_clock(world, now)

    regular = await world.gathering(world.owner, weekly(weekday="friday", start_time="19:30", time_zone="Asia/Taipei"), title="Rule changed")
    await apply_rule(
        world,
        world.owner,
        regular["id"],
        effective_from="2026-12-10",
        time_zone="Asia/Taipei",
        weekday="saturday",
        start_time="10:00",
        format="in_person",
        destination=CHURCH,
    )

    page = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in page["items"]] == [regular["id"]]
    assert page["items"][0]["gathering"]["nextStart"] == {
        "startDate": "2026-12-12",
        "startTime": "10:00",
        "timeZone": "Asia/Taipei",
        "startsAt": "2026-12-12T02:00:00Z",
    }

    # Cancel every occurrence within the 52-week look-ahead -> Regular gathering is excluded.
    all_cancelled = await world.gathering(world.owner, weekly(weekday="monday", start_time="19:30", time_zone="Asia/Taipei"), title="All cancelled")
    stored = world.publications.rows[next(pid for pid in world.publications.rows if str(pid) == all_cancelled["id"])]
    assert stored.gathering is not None
    for occurrence_date in original_occurrence_dates(
        stored.gathering, [], range_from=date(2026, 12, 8), range_to=date(2026, 12, 10) + timedelta(weeks=GATHERING_NEXT_START_LOOKAHEAD_WEEKS)
    ):
        await apply_occurrence(world, world.owner, all_cancelled["id"], original_date=occurrence_date.isoformat(), action="cancel")

    assert await world.feed_ids(people["member_a"], order="next_start") == [regular["id"]]


@pytest.mark.asyncio
async def test_next_start_respects_dst_transitions_across_time_zones(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    # Just before US spring-forward (2027-03-14):
    # - NY Sunday 10:00 EDT on 2027-03-14 = 14:00 UTC.
    # - Taipei Sunday 22:30 (UTC+8, no DST) on 2027-03-14 = 14:30 UTC (after NY EDT, whereas in EST NY 10:00 is 15:00 UTC, after Taipei!).
    set_clock(world, datetime(2027, 3, 1, 0, 0, tzinfo=UTC))
    ny = await world.gathering(world.owner, weekly(weekday="sunday", start_time="10:00", time_zone="America/New_York"), title="NY")
    taipei = await world.gathering(world.owner, weekly(weekday="sunday", start_time="22:30", time_zone="Asia/Taipei"), title="Taipei")
    # Skipped local time (02:30 on 2027-03-14 in NY) must not break the list; skips to 2027-03-21 02:30 EDT.
    ny_gap = await world.gathering(world.owner, weekly(weekday="sunday", start_time="02:30", time_zone="America/New_York"), title="NY 02:30")

    # On 2027-03-07 (EST, UTC-5): Taipei 22:30 (14:30Z) is BEFORE NY 10:00 (15:00Z).
    world.publication_service._clock = lambda: datetime(2027, 3, 7, 10, 0, tzinfo=UTC)
    winter_page = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in winter_page["items"]] == [taipei["id"], ny["id"], ny_gap["id"]]
    assert winter_page["items"][1]["gathering"]["nextStart"]["startsAt"] == "2027-03-07T15:00:00Z"

    # On 2027-03-14 (EDT, UTC-4): NY 10:00 (14:00Z) overtakes Taipei 22:30 (14:30Z); ny_gap skips 03-14 to 03-21.
    world.publication_service._clock = lambda: datetime(2027, 3, 14, 0, 0, tzinfo=UTC)
    spring_page = await world.feed(people["member_a"], order="next_start")
    assert [item["id"] for item in spring_page["items"]] == [ny["id"], taipei["id"], ny_gap["id"]]
    assert spring_page["items"][0]["gathering"]["nextStart"]["startsAt"] == "2027-03-14T14:00:00Z"
    assert spring_page["items"][2]["gathering"]["nextStart"]["startDate"] == "2027-03-21"


@pytest.mark.asyncio
async def test_filters_pagination_hidden_withdrawn_and_archived_group_audiences(monkeypatch) -> None:
    world, people, group_a, group_b = await gathering_world(monkeypatch)
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    set_clock(world, now)

    wide_reg = await world.gathering(world.owner, weekly(weekday="thursday", start_time="19:00", time_zone="Asia/Taipei"), title="Wide regular")
    group_a_one = await world.gathering(
        people["leader_a"], dated(start_date="2026-12-11", start_time="18:00", time_zone="Asia/Taipei"), title="Group A one-time", groups=[group_a]
    )
    hidden_one = await world.gathering(
        people["leader_a"], dated(start_date="2026-12-10", start_time="09:00", time_zone="Asia/Taipei"), title="Hidden", groups=[group_a]
    )
    withdrawn_one = await world.gathering(world.owner, dated(start_date="2026-12-10", start_time="08:00", time_zone="Asia/Taipei"), title="Withdrawn")
    archived_group_one = await world.gathering(
        world.owner, dated(start_date="2026-12-09", start_time="20:00", time_zone="Asia/Taipei"), title="Archived group", groups=[group_b]
    )

    await world.hide(world.owner, hidden_one["id"])
    await world.withdraw(world.owner, withdrawn_one["id"])
    await world.archive_group(world.owner, group_b)

    # Regular member in Group A: sees wide_reg (Thu 12-10 19:00) and group_a_one (Fri 12-11 18:00).
    # Excludes withdrawn, hidden, and archived group_b.
    assert await world.feed_ids(people["member_a"], order="next_start") == [wide_reg["id"], group_a_one["id"]]
    # Former member of archived Group B does not see archived_group_one either.
    assert await world.feed_ids(people["member_b"], order="next_start") == [wide_reg["id"]]
    assert await world.feed_ids(people["member_b"], order="next_start", group_id=group_b) == []
    assert await world.feed_ids(people["member_a"], order="next_start", scope="fellowship") == [wide_reg["id"]]
    assert await world.feed_ids(people["member_a"], order="next_start", scope="groups") == [group_a_one["id"]]
    assert await world.feed_ids(people["member_a"], order="next_start", group_id=group_a) == [group_a_one["id"]]
    assert await world.feed_ids(people["member_a"], order="next_start", group_id=group_b) == []
    assert await world.feed_ids(people["member_a"], order="next_start", gathering_schedule="regular") == [wide_reg["id"]]
    assert await world.feed_ids(people["member_a"], order="next_start", gathering_schedule="one_time") == [group_a_one["id"]]
    assert await world.feed_ids(people["member_a"], order="next_start", pinned=True) == []

    # Author (leader_a) still sees their hidden gathering via own-content path (with rsvp.counts null).
    leader_page = await world.feed(people["leader_a"], order="next_start", own=True)
    assert [item["id"] for item in leader_page["items"]] == [hidden_one["id"], group_a_one["id"]]
    assert leader_page["items"][0]["status"] == "hidden"
    assert leader_page["items"][0]["rsvp"]["counts"] is None

    # Owner sees archived-group and hidden gatherings too, and pagination counts the filtered upcoming set.
    owner_p0 = await world.feed(world.owner, order="next_start", page=0, page_size=2)
    owner_p1 = await world.feed(world.owner, order="next_start", page=1, page_size=2)
    assert [item["id"] for item in owner_p0["items"] + owner_p1["items"]] == [archived_group_one["id"], hidden_one["id"], wide_reg["id"], group_a_one["id"]]
    assert (owner_p0["total"], owner_p0["totalPages"]) == (4, 2)
    archived_item = owner_p0["items"][0]
    assert archived_item["audience"]["groups"][0]["status"] == "archived"
    assert (archived_item["viewer"]["canRsvp"], archived_item["viewer"]["canComment"]) == (False, False)

    # Filter validation errors.
    await expect_error(world.feed(people["member_a"], order="soonest"), 400, FellowshipErrorCode.INVALID_PUBLICATION_FILTER)
    await expect_error(world.feed(people["member_a"], kind="post", order="next_start"), 400, FellowshipErrorCode.INVALID_PUBLICATION_FILTER)
    await expect_error(
        world.feed(people["member_a"], order="next_start", scope="fellowship", group_id=group_a), 400, FellowshipErrorCode.INVALID_PUBLICATION_FILTER
    )
    await expect_error(world.feed(people["member_a"], order="next_start", group_id=uuid4()), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
