"""HTTP seam for Regular-gathering occurrences, single-occurrence changes, and dated rule changes (ROO-137 / ROO-185).

Reuses the gathering world: occurrences, exceptions, and dated rules hang off a Regular gathering
publication, so audiences, authorship, hiding, and archival behave exactly as for other publications.
Preview and apply return the same shape, so a client can confirm what it saw is what persisted.
"""

from datetime import UTC, date, datetime, time
from typing import Optional
from uuid import UUID

import pytest

from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.routers.apis.v1.fellowship_publications import (
    apply_occurrence_change,
    apply_rule_change,
    list_gathering_occurrences,
    preview_occurrence_change,
    preview_rule_change,
)
from portal.serializers.apis.v1.fellowship_publications import OccurrenceChangeRequest, RuleChangeRequest
from tests.routers.apis.v1.test_fellowship_gatherings import CHURCH, CHURCH_RESPONSE, LINKED, LINKED_RESPONSE, MEET, dated, gathering_world, weekly
from tests.routers.apis.v1.test_fellowship_groups import expect_error


def freeze_occurrence_today(monkeypatch, day: str) -> None:
    """Pin the publication world's clock to noon UTC on `day`, the same local date in Asia/Taipei and America/New_York."""
    frozen = datetime.combine(date.fromisoformat(day), time(12, 0), tzinfo=UTC)
    monkeypatch.setattr("tests.routers.apis.v1.test_fellowship_publications.START", frozen)


async def occurrence_page(world, actor: EndUser, publication_id: str, *, after: Optional[str] = None, limit: int = 10) -> dict:
    world.act_as(actor)
    response = await list_gathering_occurrences(
        fellowship_id=world.fellowship_id, publication_id=UUID(publication_id), after=after, limit=limit, publication_service=world.publication_service
    )
    return response.model_dump(mode="json", by_alias=True)


async def occurrences(world, actor: EndUser, publication_id: str, *, after: Optional[str] = None, limit: int = 50) -> list[dict]:
    return (await occurrence_page(world, actor, publication_id, after=after, limit=limit))["items"]


async def preview_occurrence(world, actor: EndUser, publication_id: str, **payload) -> dict:
    world.act_as(actor)
    response = await preview_occurrence_change(
        fellowship_id=world.fellowship_id,
        publication_id=UUID(publication_id),
        request=OccurrenceChangeRequest.model_validate(payload),
        publication_service=world.publication_service,
    )
    return response.model_dump(mode="json", by_alias=True)


async def apply_occurrence(world, actor: EndUser, publication_id: str, **payload) -> dict:
    world.act_as(actor)
    response = await apply_occurrence_change(
        fellowship_id=world.fellowship_id,
        publication_id=UUID(publication_id),
        request=OccurrenceChangeRequest.model_validate(payload),
        publication_service=world.publication_service,
    )
    return response.model_dump(mode="json", by_alias=True)


async def preview_rule(world, actor: EndUser, publication_id: str, **payload) -> dict:
    world.act_as(actor)
    response = await preview_rule_change(
        fellowship_id=world.fellowship_id,
        publication_id=UUID(publication_id),
        request=RuleChangeRequest.model_validate(payload),
        publication_service=world.publication_service,
    )
    return response.model_dump(mode="json", by_alias=True)


async def apply_rule(world, actor: EndUser, publication_id: str, **payload) -> dict:
    world.act_as(actor)
    response = await apply_rule_change(
        fellowship_id=world.fellowship_id,
        publication_id=UUID(publication_id),
        request=RuleChangeRequest.model_validate(payload),
        publication_service=world.publication_service,
    )
    return response.model_dump(mode="json", by_alias=True)


def originals(items: list[dict]) -> list[str]:
    return [item["originalDate"] for item in items]


def occurrence_on(items: list[dict], original_date: str) -> dict:
    return next(item for item in items if item["originalDate"] == original_date)


# Fridays in March 2026: the 6th, 13th, 20th, and 27th.


# --- Occurrence changes -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rescheduling_one_occurrence_previews_exactly_what_it_applies(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    before = await occurrences(world, world.owner, event["id"], limit=4)
    assert originals(before) == ["2026-03-06", "2026-03-13", "2026-03-20", "2026-03-27"]

    preview = await preview_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="reschedule", start_date="2026-03-14")
    applied = await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="reschedule", start_date="2026-03-14")
    assert preview == applied

    moved = occurrence_on(applied["after"], "2026-03-13")
    assert (moved["startDate"], moved["startTime"], moved["hasException"]) == ("2026-03-14", "19:30", True)

    after = await occurrences(world, world.owner, event["id"], limit=4)
    assert occurrence_on(after, "2026-03-13")["startDate"] == "2026-03-14"
    for untouched in ("2026-03-06", "2026-03-20", "2026-03-27"):
        listed = occurrence_on(after, untouched)
        assert (listed["startDate"], listed["hasException"]) == (untouched, False)


@pytest.mark.asyncio
async def test_cancelling_an_occurrence_and_then_restoring_it(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    cancelled = await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-20", action="cancel")
    hole = occurrence_on(cancelled["after"], "2026-03-20")
    assert (hole["isCancelled"], hole["startsAt"], hole["hasException"]) == (True, None, True)
    assert occurrence_on(await occurrences(world, world.owner, event["id"], after="2026-03-13", limit=1), "2026-03-20")["isCancelled"] is True

    restored = await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-20", action="restore")
    assert occurrence_on(restored["after"], "2026-03-20")["hasException"] is False
    back = occurrence_on(await occurrences(world, world.owner, event["id"], after="2026-03-13", limit=1), "2026-03-20")
    assert (back["isCancelled"], back["hasException"]) == (False, False)


@pytest.mark.asyncio
async def test_restoring_an_occurrence_with_no_exception_is_refused(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    await expect_error(
        apply_occurrence(world, world.owner, event["id"], original_date="2026-03-20", action="restore"), 400, FellowshipErrorCode.INVALID_OCCURRENCE_CHANGE
    )


@pytest.mark.asyncio
async def test_an_unknown_occurrence_date_is_refused(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    # 2026-03-12 is a Thursday: not an original Friday occurrence.
    await expect_error(
        apply_occurrence(world, world.owner, event["id"], original_date="2026-03-12", action="cancel"), 404, FellowshipErrorCode.OCCURRENCE_NOT_FOUND
    )


@pytest.mark.asyncio
async def test_a_format_override_exposes_the_new_location_and_never_a_rsvp(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], weekly(), groups=[group_a])

    applied = await apply_occurrence(world, people["leader_a"], event["id"], original_date="2026-03-13", action="update", format="online", online=MEET)
    overridden = occurrence_on(applied["after"], "2026-03-13")
    assert (overridden["format"], overridden["destination"], overridden["online"], overridden["hasException"]) == ("online", None, MEET, True)

    listed = occurrence_on(await occurrences(world, people["leader_a"], event["id"], after="2026-03-06", limit=1), "2026-03-13")
    assert (listed["format"], listed["online"]) == ("online", MEET)

    detail = await world.read(people["leader_a"], event["id"])
    assert detail["viewer"]["canRsvp"] is False
    await expect_error(world.rsvp(people["leader_a"], event["id"], "attending"), 400, FellowshipErrorCode.NOT_A_ONE_TIME_GATHERING)


@pytest.mark.asyncio
async def test_occurrence_changes_switch_destination_modes_and_apply_what_they_preview(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    preview = await preview_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="update", destination=LINKED)
    applied = await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="update", destination=LINKED)
    assert preview == applied
    assert occurrence_on(applied["after"], "2026-03-13")["destination"] == LINKED_RESPONSE
    assert occurrence_on(applied["after"], "2026-03-20")["destination"] == CHURCH_RESPONSE
    listed = occurrence_on(await occurrences(world, world.owner, event["id"], after="2026-03-06", limit=1), "2026-03-13")
    assert listed["destination"] == LINKED_RESPONSE

    address = {"mode": "address", "address": "2 Side St"}
    back = await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="update", destination=address)
    assert occurrence_on(back["after"], "2026-03-13")["destination"] == {
        "mode": "address",
        "name": None,
        "address": "2 Side St",
        "mapUrl": None,
        "coordinates": None,
    }

    moved = await apply_occurrence(
        world,
        world.owner,
        event["id"],
        original_date="2026-03-20",
        action="reschedule",
        start_date="2026-03-21",
        format="hybrid",
        destination=LINKED,
        online=MEET,
    )
    hybrid = occurrence_on(moved["after"], "2026-03-20")
    assert (hybrid["destination"], hybrid["online"]) == (LINKED_RESPONSE, MEET)


@pytest.mark.asyncio
async def test_map_link_changes_are_refused_until_the_rollout_enables_them(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    world.publication_service = FellowshipPublicationService(
        end_user_repository=world.end_users,
        fellowship_repository=world.fellowships,
        group_repository=world.groups,
        publication_repository=world.publications,
        clock=lambda: datetime(2026, 3, 1, 12, 0, tzinfo=UTC),
        map_link_destinations_enabled=False,
    )

    await expect_error(
        apply_occurrence(world, world.owner, event["id"], original_date="2026-03-13", action="update", destination=LINKED),
        400,
        FellowshipErrorCode.GATHERING_MAP_LINKS_DISABLED,
    )
    await expect_error(
        apply_rule(
            world,
            world.owner,
            event["id"],
            effective_from="2026-03-16",
            time_zone="Asia/Taipei",
            weekday="monday",
            start_time="20:00",
            format="in_person",
            destination=LINKED,
        ),
        400,
        FellowshipErrorCode.GATHERING_MAP_LINKS_DISABLED,
    )


# --- Dated rule changes -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_rule_change_to_a_map_link_applies_what_it_previews_and_shows_in_rules(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    change = {
        "effective_from": "2026-03-16",
        "time_zone": "Asia/Taipei",
        "weekday": "monday",
        "start_time": "20:00",
        "format": "hybrid",
        "destination": LINKED,
        "online": MEET,
    }

    preview = await preview_rule(world, world.owner, event["id"], **change)
    applied = await apply_rule(world, world.owner, event["id"], **change)

    assert preview == applied
    assert {item["destination"]["mode"] for item in applied["before"]} == {"address"}
    assert all(item["destination"] == LINKED_RESPONSE and item["online"] == MEET for item in applied["after"])
    rules = (await world.read(world.owner, event["id"]))["gathering"]["rules"]
    assert [rule["destination"] for rule in rules] == [CHURCH_RESPONSE, LINKED_RESPONSE]


@pytest.mark.asyncio
async def test_a_dated_rule_change_keeps_earlier_weeks_and_moves_later_ones(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    preview = await preview_rule(
        world,
        world.owner,
        event["id"],
        effective_from="2026-03-16",
        time_zone="Asia/Taipei",
        weekday="monday",
        start_time="20:00",
        format="in_person",
        destination=CHURCH,
    )
    assert {item["startTime"] for item in preview["before"]} == {"19:30"}
    assert {item["startTime"] for item in preview["after"]} == {"20:00"}
    assert all(date.fromisoformat(item["originalDate"]).weekday() == 4 for item in preview["before"])  # Friday
    assert all(date.fromisoformat(item["originalDate"]).weekday() == 0 for item in preview["after"])  # Monday

    applied = await apply_rule(
        world,
        world.owner,
        event["id"],
        effective_from="2026-03-16",
        time_zone="Asia/Taipei",
        weekday="monday",
        start_time="20:00",
        format="in_person",
        destination=CHURCH,
    )
    assert preview == applied

    after = await occurrences(world, world.owner, event["id"], limit=5)
    assert originals(after) == ["2026-03-06", "2026-03-13", "2026-03-16", "2026-03-23", "2026-03-30"]
    assert occurrence_on(after, "2026-03-13")["startTime"] == "19:30"
    assert occurrence_on(after, "2026-03-23")["startTime"] == "20:00"


@pytest.mark.asyncio
async def test_a_rule_change_preserves_a_future_exception(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    await apply_occurrence(world, world.owner, event["id"], original_date="2026-03-20", action="update", format="online", online=MEET)

    preview = await preview_rule(
        world,
        world.owner,
        event["id"],
        effective_from="2026-03-16",
        time_zone="Asia/Taipei",
        weekday="friday",
        start_time="20:00",
        format="in_person",
        destination=CHURCH,
    )
    assert originals(preview["preservedExceptions"]) == ["2026-03-20"]

    await apply_rule(
        world,
        world.owner,
        event["id"],
        effective_from="2026-03-16",
        time_zone="Asia/Taipei",
        weekday="friday",
        start_time="20:00",
        format="in_person",
        destination=CHURCH,
    )
    after = await occurrences(world, world.owner, event["id"], after="2026-03-13", limit=3)
    kept = occurrence_on(after, "2026-03-20")
    assert (kept["format"], kept["online"], kept["hasException"]) == ("online", MEET, True)
    assert occurrence_on(after, "2026-03-27")["startTime"] == "20:00"


@pytest.mark.asyncio
async def test_a_rule_change_that_conflicts_with_a_later_one_is_refused(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    await apply_rule(
        world,
        world.owner,
        event["id"],
        effective_from="2026-03-16",
        time_zone="Asia/Taipei",
        weekday="monday",
        start_time="20:00",
        format="in_person",
        destination=CHURCH,
    )

    for effective_from in ("2026-03-16", "2026-03-01"):
        await expect_error(
            preview_rule(
                world,
                world.owner,
                event["id"],
                effective_from=effective_from,
                time_zone="Asia/Taipei",
                weekday="tuesday",
                start_time="20:00",
                format="in_person",
                destination=CHURCH,
            ),
            409,
            FellowshipErrorCode.CONFLICTING_GATHERING_RULE,
        )


@pytest.mark.asyncio
async def test_a_rule_change_cannot_take_effect_before_today_in_the_gathering_zone(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-03-10")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    change = {"time_zone": "Asia/Taipei", "weekday": "monday", "start_time": "20:00", "format": "in_person", "destination": CHURCH}

    for route in (preview_rule, apply_rule):
        await expect_error(route(world, world.owner, event["id"], effective_from="2026-03-09", **change), 400, FellowshipErrorCode.INVALID_OCCURRENCE_CHANGE)
    assert (await occurrences(world, world.owner, event["id"], limit=1))[0]["startTime"] == "19:30"

    applied = await apply_rule(world, world.owner, event["id"], effective_from="2026-03-10", **change)
    assert {item["startTime"] for item in applied["after"]} == {"20:00"}


# --- Regular gatherings own their rule through these routes, not a plain edit --------------


@pytest.mark.asyncio
async def test_editing_a_regular_arrangement_points_at_the_change_routes(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    await expect_error(
        world.edit(world.owner, event["id"], title="Friday fellowship", gathering=weekly(weekday="saturday")), 400, FellowshipErrorCode.USE_GATHERING_CHANGE
    )
    renamed = await world.edit(world.owner, event["id"], title="Friday fellowship (new)", body="Bring a friend", gathering=weekly())
    assert renamed["title"] == "Friday fellowship (new)" and renamed["gathering"]["weekday"] == "friday"


@pytest.mark.asyncio
async def test_a_one_time_gathering_has_no_occurrences_or_rules(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    one_time = await world.gathering(world.owner, dated())

    await expect_error(occurrences(world, world.owner, one_time["id"]), 400, FellowshipErrorCode.NOT_A_REGULAR_GATHERING)
    await expect_error(
        preview_occurrence(world, world.owner, one_time["id"], original_date="2026-12-24", action="cancel"), 400, FellowshipErrorCode.NOT_A_REGULAR_GATHERING
    )
    await expect_error(
        preview_rule(
            world,
            world.owner,
            one_time["id"],
            effective_from="2026-12-24",
            time_zone="Asia/Taipei",
            weekday="friday",
            start_time="20:00",
            format="in_person",
            destination=CHURCH,
        ),
        400,
        FellowshipErrorCode.NOT_A_REGULAR_GATHERING,
    )


# --- Time zones ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_occurrences_follow_daylight_saving_in_their_zone(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-07-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly(weekday="sunday", start_time="10:00", time_zone="America/New_York"))

    summer = await occurrences(world, world.owner, event["id"], after="2026-07-04", limit=1)
    winter = await occurrences(world, world.owner, event["id"], after="2026-12-05", limit=1)

    assert summer[0]["startsAt"] == "2026-07-05T14:00:00Z"  # EDT, UTC-4
    assert winter[0]["startsAt"] == "2026-12-06T15:00:00Z"  # EST, UTC-5


# --- Forward occurrence paging (ROO-185) -----------------------------------------------------


@pytest.mark.asyncio
async def test_occurrence_pages_forward_with_after_and_limit(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-12-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    first = await occurrence_page(world, world.owner, event["id"], limit=2)
    assert originals(first["items"]) == ["2026-12-04", "2026-12-11"]
    assert first["nextAfter"] == "2026-12-11"

    second = await occurrence_page(world, world.owner, event["id"], after=first["nextAfter"], limit=2)
    larger = await occurrence_page(world, world.owner, event["id"], limit=4)
    assert originals(first["items"] + second["items"]) == originals(larger["items"])


@pytest.mark.asyncio
async def test_occurrence_page_refuses_out_of_range_limit_and_invalid_after(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-12-01")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())

    for limit in (0, 51, -1):
        await expect_error(occurrence_page(world, world.owner, event["id"], limit=limit), 400, FellowshipErrorCode.INVALID_OCCURRENCE_PAGE)
    await expect_error(occurrence_page(world, world.owner, event["id"], after="not-a-date"), 400, FellowshipErrorCode.INVALID_OCCURRENCE_PAGE)


@pytest.mark.asyncio
async def test_occurrence_page_includes_a_past_original_moved_onto_today_or_later(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-12-04")
    world, _, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, weekly())
    await apply_occurrence(world, world.owner, event["id"], original_date="2026-11-27", action="reschedule", start_date="2026-12-05")

    first = await occurrence_page(world, world.owner, event["id"], limit=3)

    assert originals(first["items"]) == ["2026-11-27", "2026-12-04", "2026-12-11"]
    assert occurrence_on(first["items"], "2026-11-27")["startDate"] == "2026-12-05"
