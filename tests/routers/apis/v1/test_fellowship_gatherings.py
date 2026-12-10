"""HTTP seam for Regular gatherings, One-time gatherings, locations, and RSVPs (ROO-135).

Reuses the publication world: Gatherings are a publication kind, so audiences, transfer, archive,
hiding, departure, and comments behave exactly as they do for other publications.
"""

from uuid import UUID

import pytest
from pydantic import ValidationError

from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.routers.apis.v1.fellowship_publications import rsvp
from portal.serializers.apis.v1.fellowship_publications import GatheringRequest, RsvpRequest
from tests.routers.apis.v1.test_fellowship_groups import expect_error
from tests.routers.apis.v1.test_fellowship_prayers_and_comments import World as PrayerWorld
from tests.routers.apis.v1.test_fellowship_publications import EVERYONE, setup

CHURCH = {"name": "Grace Church", "address": "1 Main St, Taipei"}
CHURCH_RESPONSE = {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei", "mapUrl": None, "coordinates": None}
MEET = {"url": "https://meet.example.com/abc"}
APPLE_LINK = "https://maps.apple.com/place?place-id=I7C250D2CDCB364A&name=Grace%20Church"
GOOGLE_LINK = "https://maps.app.goo.gl/AbCdEf123"
LINKED = {"mode": "link", "name": "Grace Church, room 3F", "map_url": APPLE_LINK}
LINKED_RESPONSE = {"mode": "link", "name": "Grace Church, room 3F", "address": None, "mapUrl": APPLE_LINK, "coordinates": None}


def weekly(**overrides) -> dict:
    return {
        "schedule": "regular",
        "time_zone": "Asia/Taipei",
        "weekday": "friday",
        "start_time": "19:30",
        "format": "in_person",
        "destination": CHURCH,
        **overrides,
    }


def dated(**overrides) -> dict:
    return {
        "schedule": "one_time",
        "time_zone": "Asia/Taipei",
        "start_date": "2026-12-24",
        "start_time": "19:00",
        "format": "in_person",
        "destination": CHURCH,
        **overrides,
    }


class World(PrayerWorld):
    async def gathering(self, actor: EndUser, arrangement: dict, *, groups=(), title="Friday fellowship", body="All welcome", **kwargs) -> dict:
        return await self.publish(actor, kind="gathering", title=title, body=body, groups=groups, gathering=arrangement, **kwargs)

    async def rsvp(self, actor: EndUser, publication_id: str, answer: str) -> dict:
        self.act_as(actor)
        response = await rsvp(
            fellowship_id=self.fellowship_id,
            publication_id=UUID(publication_id),
            request=RsvpRequest(answer=answer),
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)


async def gathering_world(monkeypatch):
    return await setup(monkeypatch, World)


# --- Regular gatherings -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_group_leader_organizes_a_regular_weekly_gathering_with_no_rsvp_surface(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)

    payload = await world.gathering(people["leader_a"], weekly(), groups=[group_a])

    assert payload["kind"] == "gathering" and payload["title"] == "Friday fellowship"
    assert payload["gathering"] == {
        "schedule": "regular",
        "timeZone": "Asia/Taipei",
        "weekday": "friday",
        "startDate": None,
        "startTime": "19:30",
        "startsAt": None,
        "nextStart": None,
        "format": "in_person",
        "destination": CHURCH_RESPONSE,
        "online": None,
        "rules": [
            {
                "effectiveFrom": None,
                "timeZone": "Asia/Taipei",
                "weekday": "friday",
                "startTime": "19:30",
                "format": "in_person",
                "destination": CHURCH_RESPONSE,
                "online": None,
            }
        ],
    }
    assert payload["rsvp"] is None
    assert payload["viewer"]["canRsvp"] is False
    assert payload["prayer"] is None and payload["commentCount"] == 0
    assert await world.readers(payload["id"], people) == {"owner", "admin", "leader_a", "member_a"}
    member_view = await world.read(people["member_a"], payload["id"])
    assert (member_view["rsvp"], member_view["viewer"]["canRsvp"], member_view["viewer"]["canComment"]) == (None, False, True)


@pytest.mark.asyncio
async def test_regular_gatherings_refuse_every_rsvp(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    regular = await world.gathering(people["leader_a"], weekly(), groups=[group_a])
    post = await world.publish(people["member_a"], kind="post", groups=[group_a])

    for publication in (regular, post):
        for person in ("member_a", "leader_a", "owner"):
            await expect_error(world.rsvp(people[person], publication["id"], "attending"), 400, FellowshipErrorCode.NOT_A_ONE_TIME_GATHERING)
    assert (await world.read(people["owner"], regular["id"]))["rsvp"] is None


# --- Organizer permissions and audiences --------------------------------------------------


@pytest.mark.asyncio
async def test_gatherings_follow_announcement_organizer_permissions(monkeypatch) -> None:
    world, people, group_a, group_b = await gathering_world(monkeypatch)

    await world.gathering(world.owner, weekly())
    await world.gathering(people["admin"], dated(), groups=[group_a, group_b])
    await world.gathering(people["leader_a"], dated(), groups=[group_a])
    await expect_error(world.gathering(people["leader_a"], weekly()), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.gathering(people["leader_a"], weekly(), groups=[group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    for member in ("member_a", "unassigned"):
        await expect_error(world.gathering(people[member], weekly()), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.gathering(people["member_a"], weekly(), groups=[group_a]), 403, FellowshipErrorCode.PERMISSION_DENIED)

    leader_options = await world.options(people["leader_a"], "gathering")
    assert (leader_options["canPublish"], leader_options["fellowshipWide"], [group["name"] for group in leader_options["groups"]]) == (True, False, ["A"])
    assert (await world.options(people["member_a"], "gathering"))["canPublish"] is False
    owner_options = await world.options(world.owner, "gathering")
    assert (owner_options["fellowshipWide"], owner_options["multipleGroups"]) == (True, True)


@pytest.mark.asyncio
async def test_a_fellowship_wide_gathering_reaches_every_member(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)

    payload = await world.gathering(world.owner, dated())

    assert await world.readers(payload["id"], people) == EVERYONE


@pytest.mark.asyncio
async def test_lists_narrow_to_gatherings_and_to_one_schedule(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    regular = await world.gathering(people["leader_a"], weekly(), groups=[group_a])
    one_time = await world.gathering(people["leader_a"], dated(), groups=[group_a])
    post = await world.publish(people["member_a"], kind="post", groups=[group_a])

    assert await world.feed_ids(people["member_a"]) == [post["id"], one_time["id"], regular["id"]]
    assert await world.feed_ids(people["member_a"], kind="gathering") == [one_time["id"], regular["id"]]
    assert await world.feed_ids(people["member_a"], gathering_schedule="regular") == [regular["id"]]
    assert await world.feed_ids(people["member_a"], kind="gathering", gathering_schedule="one_time") == [one_time["id"]]
    assert await world.feed_ids(people["member_b"], kind="gathering") == []
    await expect_error(world.feed(people["member_a"], gathering_schedule="monthly"), 400, FellowshipErrorCode.INVALID_GATHERING)


# --- One-time gatherings and RSVPs --------------------------------------------------------


@pytest.mark.asyncio
async def test_a_one_time_gathering_starts_in_its_own_time_zone_and_takes_three_answers(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)

    payload = await world.gathering(people["leader_a"], dated(), groups=[group_a], title="Christmas Eve")

    assert {key: payload["gathering"][key] for key in ("schedule", "weekday", "startDate", "startTime", "startsAt")} == {
        "schedule": "one_time",
        "weekday": None,
        "startDate": "2026-12-24",
        "startTime": "19:00",
        "startsAt": "2026-12-24T11:00:00Z",
    }
    assert payload["rsvp"] == {"counts": {"attending": 0, "uncertain": 0, "unavailable": 0}, "viewerAnswer": None}
    assert payload["viewer"]["canRsvp"] is True


@pytest.mark.asyncio
async def test_a_new_answer_replaces_the_previous_one(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], dated(), groups=[group_a])

    first = await world.rsvp(people["member_a"], event["id"], "attending")
    again = await world.rsvp(people["member_a"], event["id"], "attending")
    changed = await world.rsvp(people["member_a"], event["id"], "uncertain")
    await world.rsvp(people["leader_a"], event["id"], "unavailable")
    await world.rsvp(world.owner, event["id"], "attending")

    assert first["rsvp"] == again["rsvp"] == {"counts": {"attending": 1, "uncertain": 0, "unavailable": 0}, "viewerAnswer": "attending"}
    assert changed["rsvp"] == {"counts": {"attending": 0, "uncertain": 1, "unavailable": 0}, "viewerAnswer": "uncertain"}
    for person, answer in (("member_a", "uncertain"), ("leader_a", "unavailable"), ("owner", "attending"), ("admin", None)):
        detail = await world.read(people[person], event["id"])
        listed = next(item for item in (await world.feed(people[person], kind="gathering"))["items"] if item["id"] == event["id"])
        assert detail["rsvp"] == listed["rsvp"] == {"counts": {"attending": 1, "uncertain": 1, "unavailable": 1}, "viewerAnswer": answer}


@pytest.mark.asyncio
async def test_unknown_answers_are_refused(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], dated(), groups=[group_a])

    await expect_error(world.rsvp(people["member_a"], event["id"], "maybe"), 400, FellowshipErrorCode.INVALID_RSVP_ANSWER)


@pytest.mark.asyncio
async def test_only_the_audience_answers_and_departed_members_stop_counting(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], dated(), groups=[group_a])
    await world.rsvp(people["member_a"], event["id"], "attending")

    await expect_error(world.rsvp(people["member_b"], event["id"], "attending"), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await world.leave(people["member_a"])

    await expect_error(world.rsvp(people["member_a"], event["id"], "attending"), 403, FellowshipErrorCode.NOT_MEMBER)
    assert (await world.read(people["leader_a"], event["id"]))["rsvp"]["counts"] == {"attending": 0, "uncertain": 0, "unavailable": 0}


@pytest.mark.asyncio
async def test_rejoining_does_not_bring_back_an_answer_given_under_the_old_membership(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)
    event = await world.gathering(world.owner, dated())
    await world.rsvp(people["unassigned"], event["id"], "attending")
    token = await world.invite(world.owner)

    await world.leave(people["unassigned"])
    await world.join(people["unassigned"], token)

    rejoined = await world.read(people["unassigned"], event["id"])
    assert rejoined["rsvp"] == {"counts": {"attending": 0, "uncertain": 0, "unavailable": 0}, "viewerAnswer": None}
    answered = await world.rsvp(people["unassigned"], event["id"], "uncertain")
    assert answered["rsvp"] == {"counts": {"attending": 0, "uncertain": 1, "unavailable": 0}, "viewerAnswer": "uncertain"}


@pytest.mark.asyncio
async def test_hidden_or_archived_gatherings_take_no_new_answers(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    hidden = await world.gathering(world.owner, dated())
    archived = await world.gathering(people["leader_a"], dated(), groups=[group_a])
    await world.rsvp(people["member_a"], archived["id"], "attending")

    await world.hide(world.owner, hidden["id"])
    await world.archive_group(world.owner, group_a)

    await expect_error(world.rsvp(world.owner, hidden["id"], "attending"), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)
    await expect_error(world.rsvp(world.owner, archived["id"], "attending"), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    history = await world.read(world.owner, archived["id"])
    assert (history["rsvp"]["counts"]["attending"], history["viewer"]["canRsvp"]) == (1, False)


@pytest.mark.asyncio
async def test_the_own_content_path_shows_the_arrangement_but_not_the_answers(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], dated(), groups=[group_a])
    await world.rsvp(people["member_a"], event["id"], "attending")
    await world.rsvp(people["leader_a"], event["id"], "uncertain")

    await world.hide(world.owner, event["id"])

    as_author = await world.read(people["leader_a"], event["id"])
    assert as_author["status"] == "hidden"
    assert as_author["gathering"]["destination"]["address"] == "1 Main St, Taipei"
    assert as_author["rsvp"] == {"counts": None, "viewerAnswer": "uncertain"}
    assert (as_author["viewer"]["canRsvp"], as_author["viewer"]["canEdit"], as_author["viewer"]["canWithdraw"]) == (False, False, True)
    await expect_error(world.rsvp(people["leader_a"], event["id"], "attending"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.read(world.owner, event["id"]))["rsvp"]["counts"] == {"attending": 1, "uncertain": 1, "unavailable": 0}


# --- Locations ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_online_and_hybrid_gatherings_keep_the_link_and_the_destination_apart(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)

    online = await world.gathering(world.owner, weekly(format="online", destination=None, online=MEET))
    pinned = {**CHURCH, "coordinates": {"latitude": 25.033, "longitude": 121.5654}}
    hybrid = await world.gathering(world.owner, dated(format="hybrid", destination=pinned, online=MEET))

    assert (online["gathering"]["format"], online["gathering"]["destination"], online["gathering"]["online"]) == ("online", None, MEET)
    assert hybrid["gathering"]["format"] == "hybrid"
    assert hybrid["gathering"]["destination"] == {
        "mode": "address",
        "mapUrl": None,
        "name": "Grace Church",
        "address": "1 Main St, Taipei",
        "coordinates": {"latitude": 25.033, "longitude": 121.5654},
    }
    assert hybrid["gathering"]["online"] == MEET


@pytest.mark.asyncio
async def test_unresolved_destinations_keep_their_readable_address_without_invented_coordinates(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)

    payload = await world.gathering(world.owner, weekly(destination={"address": "  Back room, 3F  "}))

    assert payload["gathering"]["destination"] == {"mode": "address", "name": None, "address": "Back room, 3F", "mapUrl": None, "coordinates": None}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arrangement",
    [
        weekly(destination=None),
        weekly(online=MEET),
        weekly(format="online", destination=None),
        weekly(format="online", online=MEET),
        weekly(format="hybrid", online=None),
        weekly(format="hybrid", destination=None, online=MEET),
        weekly(format="online", destination=None, online={"url": "javascript:alert(1)"}),
        weekly(destination={"address": "   "}),
        weekly(destination={"name": "Hall"}),
        weekly(time_zone="Mars/Olympus"),
        weekly(weekday=None),
        weekly(weekday="funday"),
        weekly(start_date="2026-12-24"),
        weekly(start_time="19:30:15"),
        dated(start_date=None),
        dated(weekday="friday"),
        dated(time_zone="America/New_York", start_date="2027-03-14", start_time="02:30"),
        weekly(schedule="monthly"),
        weekly(format="radio"),
    ],
)
async def test_invalid_arrangements_are_refused_with_one_error_code(monkeypatch, arrangement) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)

    await expect_error(world.gathering(world.owner, arrangement), 400, FellowshipErrorCode.INVALID_GATHERING)


@pytest.mark.parametrize(
    "arrangement",
    [
        weekly(destination={**CHURCH, "coordinates": {"latitude": 91, "longitude": 0}}),
        weekly(destination={**CHURCH, "coordinates": {"latitude": 0, "longitude": 181}}),
        weekly(destination={**CHURCH, "coordinates": {"latitude": 25.0}}),
        weekly(organizer="me"),
        weekly(destination={**LINKED, "map_url": "https://maps.apple.com/place?name=" + "a" * 2048}),
        weekly(destination={**LINKED, "name": "a" * 121}),
        weekly(destination={**LINKED, "url": APPLE_LINK}),
    ],
)
def test_request_validation_refuses_impossible_coordinates_and_unknown_fields(arrangement) -> None:
    with pytest.raises(ValidationError):
        GatheringRequest.model_validate(arrangement)


# --- Address or map-link destinations (ROO-236) -------------------------------------------


@pytest.mark.asyncio
async def test_a_map_link_destination_has_a_name_and_link_but_no_address(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)

    payload = await world.gathering(people["leader_a"], weekly(destination=LINKED), groups=[group_a])

    assert payload["gathering"]["destination"] == LINKED_RESPONSE
    assert payload["gathering"]["rules"][0]["destination"] == LINKED_RESPONSE
    assert (await world.read(people["member_a"], payload["id"]))["gathering"]["destination"] == LINKED_RESPONSE


@pytest.mark.asyncio
async def test_a_hybrid_gathering_keeps_its_map_link_apart_from_its_join_link(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    linked = {"mode": "link", "name": "Grace Church", "map_url": GOOGLE_LINK}

    payload = await world.gathering(world.owner, dated(format="hybrid", destination=linked, online=MEET))

    assert payload["gathering"]["destination"] == {"mode": "link", "name": "Grace Church", "address": None, "mapUrl": GOOGLE_LINK, "coordinates": None}
    assert payload["gathering"]["online"] == MEET


@pytest.mark.asyncio
async def test_requests_without_a_mode_stay_address_destinations_with_their_deprecated_coordinates(monkeypatch) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)
    pinned = {**CHURCH, "coordinates": {"latitude": 25.033, "longitude": 121.5654}}

    legacy = await world.gathering(world.owner, dated(destination=pinned))
    explicit = await world.gathering(world.owner, dated(destination={"mode": "address", **CHURCH}))

    assert legacy["gathering"]["destination"] == {**CHURCH_RESPONSE, "coordinates": {"latitude": 25.033, "longitude": 121.5654}}
    assert explicit["gathering"]["destination"] == CHURCH_RESPONSE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "destination",
    [
        {"mode": "map", **CHURCH},
        {"mode": "", **CHURCH},
        {"mode": "link", "map_url": APPLE_LINK},
        {"mode": "link", "name": "   ", "map_url": APPLE_LINK},
        {"mode": "link", "name": "Hall"},
        {**LINKED, "address": "1 Main St"},
        {**LINKED, "coordinates": {"latitude": 25.0, "longitude": 121.0}},
        {**CHURCH, "map_url": APPLE_LINK},
        {"name": "Hall", "map_url": APPLE_LINK},
        {**LINKED, "map_url": "https://example.com/maps/place/Grace"},
        {**LINKED, "map_url": "https://maps.apple.com.evil.example/place"},
        {**LINKED, "map_url": "https://user:pass@maps.apple.com/place"},
        {**LINKED, "map_url": "http://maps.apple.com/place"},
        {**LINKED, "map_url": "https://meet.example.com/abc"},
    ],
)
async def test_contradictory_or_unsupported_destinations_are_refused(monkeypatch, destination) -> None:
    world, _, _, _ = await gathering_world(monkeypatch)

    await expect_error(world.gathering(world.owner, weekly(destination=destination)), 400, FellowshipErrorCode.INVALID_GATHERING)


@pytest.mark.asyncio
async def test_switching_modes_in_an_edit_keeps_nothing_from_the_previous_mode(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    pinned = {**CHURCH, "coordinates": {"latitude": 25.033, "longitude": 121.5654}}
    event = await world.gathering(people["leader_a"], dated(destination=pinned), groups=[group_a])

    linked = await world.edit(people["leader_a"], event["id"], title="Christmas Eve", gathering=dated(destination=LINKED))
    assert linked["gathering"]["destination"] == LINKED_RESPONSE

    back = await world.edit(people["leader_a"], event["id"], title="Christmas Eve", gathering=dated(destination={"mode": "address", "address": "2 Side St"}))
    assert back["gathering"]["destination"] == {"mode": "address", "name": None, "address": "2 Side St", "mapUrl": None, "coordinates": None}
    assert (await world.read(people["leader_a"], event["id"]))["gathering"]["destination"] == back["gathering"]["destination"]


@pytest.mark.asyncio
async def test_map_link_writes_are_refused_until_the_rollout_enables_them(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    linked = await world.gathering(people["leader_a"], weekly(destination=LINKED), groups=[group_a])
    world.publication_service = FellowshipPublicationService(
        end_user_repository=world.end_users,
        fellowship_repository=world.fellowships,
        group_repository=world.groups,
        publication_repository=world.publications,
        map_link_destinations_enabled=False,
    )

    await expect_error(world.gathering(world.owner, dated(destination=LINKED)), 400, FellowshipErrorCode.GATHERING_MAP_LINKS_DISABLED)
    assert (await world.gathering(world.owner, dated()))["gathering"]["destination"] == CHURCH_RESPONSE
    assert (await world.read(people["member_a"], linked["id"]))["gathering"]["destination"] == LINKED_RESPONSE


# --- Required details ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_gathering_needs_a_title_and_an_arrangement_and_other_kinds_refuse_one(monkeypatch) -> None:
    world, people, _, _ = await gathering_world(monkeypatch)

    await expect_error(world.publish(world.owner, kind="gathering", title="Friday"), 400, FellowshipErrorCode.INVALID_GATHERING)
    await expect_error(world.gathering(world.owner, weekly(), title="   "), 400, FellowshipErrorCode.INVALID_GATHERING)
    for kind in ("post", "announcement", "prayer", "share"):
        await expect_error(world.publish(world.owner, kind=kind, gathering=weekly()), 400, FellowshipErrorCode.GATHERING_DETAILS_NOT_ALLOWED)


# --- Editing ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_organizer_edits_the_arrangement_and_answers_survive(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    event = await world.gathering(people["leader_a"], dated(), groups=[group_a])
    await world.rsvp(people["member_a"], event["id"], "attending")

    moved = await world.edit(
        people["leader_a"],
        event["id"],
        title="Christmas Eve (moved)",
        body="Now online too",
        gathering=dated(start_date="2026-12-23", start_time="20:00", format="hybrid", online=MEET),
    )

    assert moved["title"] == "Christmas Eve (moved)" and moved["editedAt"] is not None
    assert (moved["gathering"]["startsAt"], moved["gathering"]["format"], moved["gathering"]["online"]) == ("2026-12-23T12:00:00Z", "hybrid", MEET)
    assert moved["rsvp"]["counts"]["attending"] == 1


@pytest.mark.asyncio
async def test_editing_keeps_the_schedule_kind_and_needs_the_arrangement(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    regular = await world.gathering(people["leader_a"], weekly(), groups=[group_a])
    post = await world.publish(people["member_a"], kind="post", groups=[group_a])

    await expect_error(world.edit(people["leader_a"], regular["id"], title="Friday", gathering=dated()), 400, FellowshipErrorCode.GATHERING_SCHEDULE_FIXED)
    await expect_error(world.edit(people["leader_a"], regular["id"], title="Friday"), 400, FellowshipErrorCode.INVALID_GATHERING)
    await expect_error(world.edit(people["leader_a"], regular["id"], gathering=weekly()), 400, FellowshipErrorCode.INVALID_GATHERING)
    await expect_error(world.edit(people["member_a"], post["id"], gathering=weekly()), 400, FellowshipErrorCode.GATHERING_DETAILS_NOT_ALLOWED)
    await expect_error(world.edit(world.owner, regular["id"], title="Friday", gathering=weekly()), 403, FellowshipErrorCode.PERMISSION_DENIED)
    # A Regular gathering's weekly rule is owned by rule-changes and occurrence-changes, never a plain edit.
    await expect_error(
        world.edit(people["leader_a"], regular["id"], title="Friday", gathering=weekly(weekday="saturday", time_zone="Asia/Tokyo")),
        400,
        FellowshipErrorCode.USE_GATHERING_CHANGE,
    )
    # The same arrangement with a new title and body is still a plain edit.
    renamed = await world.edit(people["leader_a"], regular["id"], title="Friday night", body="Bring a friend", gathering=weekly())
    assert (renamed["title"], renamed["gathering"]["weekday"], renamed["gathering"]["timeZone"], renamed["rsvp"]) == (
        "Friday night",
        "friday",
        "Asia/Taipei",
        None,
    )


# --- Comments -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gatherings_reuse_the_comment_thread(monkeypatch) -> None:
    world, people, group_a, _ = await gathering_world(monkeypatch)
    regular = await world.gathering(people["leader_a"], weekly(), groups=[group_a])

    await world.comment(people["member_a"], regular["id"], "I'll bring snacks")

    assert [item["body"] for item in (await world.comments(people["leader_a"], regular["id"]))["items"]] == ["I'll bring snacks"]
    assert (await world.read(people["leader_a"], regular["id"]))["commentCount"] == 1
