"""Gatherings on real PostgreSQL (ROO-135): arrangements round-trip, RSVPs replace, and the schema refuses bad shapes.

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from datetime import UTC, date, datetime, time
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio

from portal.application.fellowship.commands import (
    EditPublicationCommand,
    GatheringCommand,
    GatheringCoordinatesCommand,
    GatheringDestinationCommand,
    PublicationListQuery,
    PublishCommand,
    RsvpCommand,
)
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, GatheringDestinationMode, GatheringFormat, GatheringSchedule, RsvpAnswer
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description, skip_unless_gathering_map_links
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_publication_repository import as_request, grouped

CHURCH = GatheringDestinationCommand(name="Grace Church", address="1 Main St, Taipei")
APPLE_LINK = "https://maps.apple.com/place?place-id=I7C250D2CDCB364A&name=Grace%20Church"
LINKED = GatheringDestinationCommand(mode="link", name="Grace Church, room 3F", map_url=APPLE_LINK)
DESTINATION_COLUMNS = ("destination_name", "destination_address", "destination_map_url", "latitude", "longitude")


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    missing = await session.fetchval(
        "SELECT to_regclass('fellowship.publication_gathering') IS NULL OR to_regclass('fellowship.gathering_rsvp') IS NULL"
        " OR to_regclass('fellowship.publication_comment') IS NULL"
    )
    if missing:
        await session.close()
        pytest.skip("ROO-135 schema is not migrated yet (docs/migrations/roo-135-fellowship-gatherings-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    await skip_unless_gathering_map_links(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


def one_time(**overrides) -> GatheringCommand:
    values = {
        "schedule": "one_time",
        "time_zone": "America/New_York",
        "start_date": date(2027, 7, 4),
        "start_time": time(10, 0),
        "format": "hybrid",
        "destination": GatheringDestinationCommand(
            name="Grace Church", address="1 Main St", coordinates=GatheringCoordinatesCommand(latitude=40.7128, longitude=-74.006)
        ),
        "online_url": "https://meet.example.com/abc",
    }
    return GatheringCommand(**{**values, **overrides})


def weekly(**overrides) -> GatheringCommand:
    values = {"schedule": "regular", "time_zone": "Asia/Taipei", "weekday": "friday", "start_time": time(19, 30), "format": "in_person", "destination": CHURCH}
    return GatheringCommand(**{**values, **overrides})


def organize(committed: Committed, organizer: EndUser, gathering: GatheringCommand, *, groups=()):
    async def call(services):
        command = PublishCommand(
            fellowship_id=committed.fellowship_id,
            kind="gathering",
            title="Gathering",
            body="All welcome",
            audience_scope="groups" if groups else "fellowship",
            audience_group_ids=list(groups),
            gathering=gathering,
        )
        return (await services.publications.publish(auth_user_id=organizer.auth_user_id, command=command)).id

    return call


def answer(committed: Committed, person: EndUser, publication_id: UUID, value: str):
    async def call(services):
        command = RsvpCommand(fellowship_id=committed.fellowship_id, publication_id=publication_id, answer=value)
        return (await services.publications.rsvp(auth_user_id=person.auth_user_id, command=command)).rsvp

    return call


def read(committed: Committed, person: EndUser, publication_id: UUID):
    async def call(services):
        return await services.publications.get_publication(
            auth_user_id=person.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=publication_id
        )

    return call


@pytest.mark.asyncio
async def test_arrangements_round_trip_with_only_supplied_coordinates(committed) -> None:
    owner = await committed.fellowship_with_owner()
    hybrid = await as_request(committed, organize(committed, owner, one_time()))
    regular = await as_request(committed, organize(committed, owner, weekly(destination=GatheringDestinationCommand(address="Back room, 3F"))))

    detail = await as_request(committed, read(committed, owner, hybrid))
    page = await as_request(
        committed,
        lambda services: services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, kind="gathering")
        ),
    )

    gathering = detail.gathering
    assert (gathering.schedule, gathering.format, gathering.start_date, gathering.start_time) == (
        GatheringSchedule.ONE_TIME,
        GatheringFormat.HYBRID,
        date(2027, 7, 4),
        time(10, 0),
    )
    assert gathering.starts_at == datetime(2027, 7, 4, 14, 0, tzinfo=UTC)
    assert (gathering.destination.coordinates.latitude, gathering.destination.coordinates.longitude) == (40.7128, -74.006)
    assert gathering.online.url == "https://meet.example.com/abc"
    assert (detail.rsvp.counts.attending, detail.rsvp.viewer_answer) == (0, None)
    listed = {item.id: item for item in page.items}
    assert listed[hybrid].gathering == gathering
    assert listed[regular].gathering.destination.model_dump() == {
        "mode": GatheringDestinationMode.ADDRESS,
        "name": None,
        "address": "Back room, 3F",
        "map_url": None,
        "coordinates": None,
    }
    assert (listed[regular].gathering.weekday.value, listed[regular].rsvp) == ("friday", None)


@pytest.mark.asyncio
async def test_the_schedule_filter_runs_in_sql(committed) -> None:
    owner = await committed.fellowship_with_owner()
    regular = await as_request(committed, organize(committed, owner, weekly()))
    event = await as_request(committed, organize(committed, owner, one_time()))

    async def ids(services, schedule):
        page = await services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, gathering_schedule=schedule)
        )
        return [item.id for item in page.items]

    assert await as_request(committed, lambda services: ids(services, "regular")) == [regular]
    assert await as_request(committed, lambda services: ids(services, "one_time")) == [event]


@pytest.mark.asyncio
async def test_concurrent_and_changed_answers_keep_one_row_per_person(committed) -> None:
    owner = await committed.fellowship_with_owner()
    friend = await add_member(committed)
    event = await as_request(committed, organize(committed, owner, one_time()))

    await asyncio.gather(*(as_request(committed, answer(committed, friend, event, value)) for value in ("attending", "uncertain") * 3))
    final = await as_request(committed, answer(committed, friend, event, "unavailable"))
    await as_request(committed, answer(committed, owner, event, "attending"))

    assert (final.counts.unavailable, final.viewer_answer) == (1, RsvpAnswer.UNAVAILABLE)
    rows = await committed.session.fetchval("SELECT count(*) FROM fellowship.gathering_rsvp WHERE publication_id = $1", event)
    assert rows == 2
    detail = await as_request(committed, read(committed, friend, event))
    assert (detail.rsvp.counts.attending, detail.rsvp.counts.unavailable, detail.rsvp.viewer_answer) == (1, 1, RsvpAnswer.UNAVAILABLE)


@pytest.mark.asyncio
async def test_answers_count_only_under_a_still_active_membership(committed) -> None:
    owner = await committed.fellowship_with_owner()
    friend = await add_member(committed)
    event = await as_request(committed, organize(committed, owner, one_time()))
    await as_request(committed, answer(committed, friend, event, "attending"))

    await committed.session.fetchval(
        "UPDATE fellowship.membership SET is_deleted = true, delete_reason = 'left' WHERE fellowship_id = $1 AND user_id = $2 RETURNING id",
        committed.fellowship_id,
        friend.id,
    )
    assert (await as_request(committed, read(committed, owner, event))).rsvp.counts.attending == 0

    await committed.session.fetchval(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by)"
        " VALUES ($1, $2, 'member', now(), 'test', 'test') RETURNING id",
        committed.fellowship_id,
        friend.id,
    )
    rejoined = await as_request(committed, read(committed, friend, event))
    assert (rejoined.rsvp.counts.attending, rejoined.rsvp.viewer_answer) == (0, None)

    again = await as_request(committed, answer(committed, friend, event, "uncertain"))
    assert (again.counts.uncertain, again.counts.attending, again.viewer_answer) == (1, 0, RsvpAnswer.UNCERTAIN)
    assert await committed.session.fetchval("SELECT count(*) FROM fellowship.gathering_rsvp WHERE publication_id = $1", event) == 1


@pytest.mark.asyncio
async def test_regular_gatherings_refuse_rsvp_and_editing_keeps_the_schedule(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader = await add_member(committed)
    group = await grouped(committed, owner, leader, name="A")
    regular = await as_request(committed, organize(committed, leader, weekly(), groups=[group]))

    assert await as_request(committed, answer(committed, leader, regular, "attending")) == FellowshipErrorCode.NOT_A_ONE_TIME_GATHERING.value

    async def edit(services, gathering):
        command = EditPublicationCommand(fellowship_id=committed.fellowship_id, publication_id=regular, title="Saturday", body="Moved", gathering=gathering)
        return (await services.publications.edit(auth_user_id=leader.auth_user_id, command=command)).gathering

    refused_schedule = await as_request(committed, lambda services: edit(services, one_time()))
    # A Regular gathering's weekly rule is owned by rule-changes and occurrence-changes, never a plain edit.
    refused_rule = await as_request(
        committed, lambda services: edit(services, weekly(weekday="saturday", format="online", destination=None, online_url="https://x.test/a"))
    )
    # The same arrangement with new text is still a plain edit.
    kept = await as_request(committed, lambda services: edit(services, weekly()))

    assert refused_schedule == FellowshipErrorCode.GATHERING_SCHEDULE_FIXED.value
    assert refused_rule == FellowshipErrorCode.USE_GATHERING_CHANGE.value
    assert (kept.weekday.value, kept.format) == ("friday", GatheringFormat.IN_PERSON)
    stored = await committed.session.fetchrow(
        "SELECT weekday, format, destination_address, online_url FROM fellowship.publication_gathering WHERE publication_id = $1", regular
    )
    assert [stored[column] for column in ("weekday", "format", "destination_address", "online_url")] == ["friday", "in_person", "1 Main St, Taipei", None]


async def _insert_gathering(committed: Committed, publication_id: UUID, fellowship_id: UUID, **columns) -> None:
    values = {
        "schedule": "regular",
        "time_zone": "Asia/Taipei",
        "weekday": "friday",
        "start_date": None,
        "start_time": time(19, 30),
        "format": "in_person",
        "destination_name": None,
        "destination_address": "1 Main St",
        "destination_map_url": None,
        "latitude": None,
        "longitude": None,
        "online_url": None,
        **columns,
    }
    placeholders = ", ".join(f"${index}" for index in range(3, len(values) + 3))
    await committed.session.fetchval(
        f"INSERT INTO fellowship.publication_gathering (publication_id, fellowship_id, {', '.join(values)}, created_by, updated_by)"
        f" VALUES ($1, $2, {placeholders}, 'test', 'test') RETURNING id",
        publication_id,
        fellowship_id,
        *values.values(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "columns",
    [
        {"format": "hybrid"},
        {"format": "online"},
        {"weekday": None},
        {"start_date": date(2026, 12, 24)},
        {"schedule": "one_time", "weekday": None},
        {"latitude": 25.0},
        {"latitude": 91.0, "longitude": 0.0},
        {"weekday": "funday"},
        # ROO-236: one destination mode, a named map link, and the format rules for both modes.
        {"destination_address": None},
        {"destination_map_url": APPLE_LINK},
        {"destination_address": None, "destination_map_url": APPLE_LINK},
        {"destination_address": None, "destination_name": "Hall"},
        {"destination_address": None, "destination_name": "Hall", "destination_map_url": APPLE_LINK, "latitude": 25.0, "longitude": 121.0},
        {"format": "online", "destination_address": None, "destination_name": "Hall", "destination_map_url": APPLE_LINK, "online_url": "https://x.test/a"},
    ],
)
async def test_the_schema_refuses_arrangements_the_rules_refuse(committed, columns) -> None:
    owner = await committed.fellowship_with_owner()
    gathering = await as_request(committed, organize(committed, owner, weekly()))
    await committed.session.fetchval("DELETE FROM fellowship.publication_gathering WHERE publication_id = $1 RETURNING id", gathering)

    with pytest.raises(asyncpg.CheckViolationError):
        await _insert_gathering(committed, gathering, committed.fellowship_id, **columns)


@pytest.mark.asyncio
async def test_the_schema_takes_a_named_map_link_without_an_address(committed) -> None:
    owner = await committed.fellowship_with_owner()
    gathering = await as_request(committed, organize(committed, owner, weekly()))
    await committed.session.fetchval("DELETE FROM fellowship.publication_gathering WHERE publication_id = $1 RETURNING id", gathering)

    await _insert_gathering(committed, gathering, committed.fellowship_id, destination_address=None, destination_name="Hall", destination_map_url=APPLE_LINK)

    destination = (await as_request(committed, read(committed, owner, gathering))).gathering.destination
    assert (destination.mode, destination.name, destination.address, destination.map_url) == (GatheringDestinationMode.LINK, "Hall", None, APPLE_LINK)


@pytest.mark.asyncio
async def test_rows_from_before_map_links_read_as_address_destinations_with_their_coordinates(committed) -> None:
    owner = await committed.fellowship_with_owner()
    gathering = await as_request(committed, organize(committed, owner, weekly()))
    await committed.session.fetchval("DELETE FROM fellowship.publication_gathering WHERE publication_id = $1 RETURNING id", gathering)
    await committed.session.fetchval(
        "INSERT INTO fellowship.publication_gathering (publication_id, fellowship_id, schedule, time_zone, weekday, start_time, format,"
        " destination_name, destination_address, latitude, longitude, created_by, updated_by)"
        " VALUES ($1, $2, 'regular', 'Asia/Taipei', 'friday', '19:30', 'in_person', 'Hall', '1 Main St', 25.033, 121.5654, 'test', 'test') RETURNING id",
        gathering,
        committed.fellowship_id,
    )

    destination = (await as_request(committed, read(committed, owner, gathering))).gathering.destination

    assert (destination.mode, destination.name, destination.address, destination.map_url) == (GatheringDestinationMode.ADDRESS, "Hall", "1 Main St", None)
    assert (destination.coordinates.latitude, destination.coordinates.longitude) == (25.033, 121.5654)


@pytest.mark.asyncio
async def test_switching_destination_modes_in_an_edit_leaves_no_stale_columns(committed) -> None:
    owner = await committed.fellowship_with_owner()
    event = await as_request(committed, organize(committed, owner, one_time(destination=LINKED)))

    async def stored() -> dict:
        row = await committed.session.fetchrow(
            f"SELECT {', '.join(DESTINATION_COLUMNS)} FROM fellowship.publication_gathering WHERE publication_id = $1", event
        )
        return dict(row)

    def edit(gathering: GatheringCommand):
        async def call(services):
            command = EditPublicationCommand(fellowship_id=committed.fellowship_id, publication_id=event, title="Picnic", body="Moved", gathering=gathering)
            return (await services.publications.edit(auth_user_id=owner.auth_user_id, command=command)).gathering.destination

        return call

    linked = (await as_request(committed, read(committed, owner, event))).gathering.destination
    assert (linked.mode, linked.name, linked.address, linked.map_url) == (GatheringDestinationMode.LINK, "Grace Church, room 3F", None, APPLE_LINK)
    assert await stored() == dict(zip(DESTINATION_COLUMNS, ("Grace Church, room 3F", None, APPLE_LINK, None, None)))

    address = await as_request(committed, edit(one_time()))
    assert (address.mode, address.map_url) == (GatheringDestinationMode.ADDRESS, None)
    assert await stored() == dict(zip(DESTINATION_COLUMNS, ("Grace Church", "1 Main St", None, 40.7128, -74.006)))

    back = await as_request(committed, edit(one_time(destination=LINKED)))
    assert (back.mode, back.address, back.coordinates) == (GatheringDestinationMode.LINK, None, None)
    assert await stored() == dict(zip(DESTINATION_COLUMNS, ("Grace Church, room 3F", None, APPLE_LINK, None, None)))


@pytest.mark.asyncio
async def test_the_schema_keeps_an_arrangement_in_its_publications_fellowship_and_one_per_gathering(committed) -> None:
    owner = await committed.fellowship_with_owner()
    gathering = await as_request(committed, organize(committed, owner, weekly()))

    with pytest.raises(asyncpg.UniqueViolationError):
        await _insert_gathering(committed, gathering, committed.fellowship_id)
    await committed.session.fetchval("DELETE FROM fellowship.publication_gathering WHERE publication_id = $1 RETURNING id", gathering)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await _insert_gathering(committed, gathering, uuid4())
    with pytest.raises(asyncpg.CheckViolationError):
        await committed.session.fetchval(
            "INSERT INTO fellowship.gathering_rsvp (publication_id, user_id, membership_id, answer, answered_at, created_by, updated_by)"
            " SELECT $1, $2, id, 'maybe', now(), 'test', 'test' FROM fellowship.membership WHERE user_id = $2 AND is_deleted = false RETURNING id",
            gathering,
            owner.id,
        )


@pytest.mark.asyncio
async def test_dated_rule_versions_and_occurrence_exceptions_round_trip(committed) -> None:
    """ROO-137 persistence seam; skips until the human migration checklist is applied."""
    missing = await committed.session.fetchval(
        "SELECT to_regclass('fellowship.gathering_rule_version') IS NULL OR to_regclass('fellowship.gathering_occurrence_exception') IS NULL"
    )
    if missing:
        pytest.skip("ROO-137 schema is not migrated yet (docs/migrations/roo-137-gathering-occurrence-changes-checklist.md)")

    from portal.domain.fellowship.constants import OccurrenceExceptionKind, Weekday
    from portal.domain.fellowship.entities import GatheringDestination, GatheringOccurrenceException, GatheringRuleVersion
    from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository

    owner = await committed.fellowship_with_owner()
    gathering_id = await as_request(committed, organize(committed, owner, weekly()))
    repo = FellowshipPublicationRepository(committed.session)
    version = GatheringRuleVersion(
        effective_from=date(2027, 1, 1),
        time_zone="Asia/Taipei",
        weekday=Weekday.SATURDAY,
        start_time=time(10, 0),
        format=GatheringFormat.IN_PERSON,
        destination=GatheringDestination(name="Hall", address="2 Side St"),
        online_url=None,
    )
    exception = GatheringOccurrenceException(original_date=date(2026, 12, 11), kind=OccurrenceExceptionKind.CANCELLED)

    await repo.insert_rule_version(publication_id=gathering_id, fellowship_id=committed.fellowship_id, version=version)
    await repo.upsert_occurrence_exception(publication_id=gathering_id, fellowship_id=committed.fellowship_id, exception=exception)
    await committed.session.commit()

    assert await repo.list_rule_versions(gathering_id) == [version]
    assert await repo.list_occurrence_exceptions(gathering_id) == [exception]

    await repo.delete_occurrence_exception(publication_id=gathering_id, original_date=date(2026, 12, 11))
    await committed.session.commit()
    assert await repo.list_occurrence_exceptions(gathering_id) == []


@pytest.mark.asyncio
async def test_map_link_rule_versions_and_exception_upserts_keep_one_mode(committed) -> None:
    """ROO-236: dated rules and exceptions hold either destination mode; an upsert replaces every destination column."""
    from portal.domain.fellowship.constants import OccurrenceExceptionKind, Weekday
    from portal.domain.fellowship.entities import GatheringDestination, GatheringOccurrenceException, GatheringRuleVersion
    from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository

    owner = await committed.fellowship_with_owner()
    gathering_id = await as_request(committed, organize(committed, owner, weekly()))
    repo = FellowshipPublicationRepository(committed.session)
    linked = GatheringDestination(mode=GatheringDestinationMode.LINK, name="Hall", map_url=APPLE_LINK)
    version = GatheringRuleVersion(
        effective_from=date(2027, 1, 1),
        time_zone="Asia/Taipei",
        weekday=Weekday.SATURDAY,
        start_time=time(10, 0),
        format=GatheringFormat.HYBRID,
        destination=linked,
        online_url="https://meet.example.com/abc",
    )
    as_link = GatheringOccurrenceException(original_date=date(2026, 12, 11), kind=OccurrenceExceptionKind.OVERRIDE, destination=linked)
    as_address = GatheringOccurrenceException(
        original_date=date(2026, 12, 11),
        kind=OccurrenceExceptionKind.OVERRIDE,
        destination=GatheringDestination(mode=GatheringDestinationMode.ADDRESS, address="2 Side St"),
    )
    cancelled = GatheringOccurrenceException(original_date=date(2026, 12, 11), kind=OccurrenceExceptionKind.CANCELLED)

    async def stored_exception() -> dict:
        row = await committed.session.fetchrow(
            f"SELECT {', '.join(DESTINATION_COLUMNS)} FROM fellowship.gathering_occurrence_exception WHERE publication_id = $1", gathering_id
        )
        return dict(row)

    await repo.insert_rule_version(publication_id=gathering_id, fellowship_id=committed.fellowship_id, version=version)
    await repo.upsert_occurrence_exception(publication_id=gathering_id, fellowship_id=committed.fellowship_id, exception=as_link)
    await committed.session.commit()
    assert await repo.list_rule_versions(gathering_id) == [version]
    assert await repo.list_occurrence_exceptions(gathering_id) == [as_link]

    await repo.upsert_occurrence_exception(publication_id=gathering_id, fellowship_id=committed.fellowship_id, exception=as_address)
    await committed.session.commit()
    assert await repo.list_occurrence_exceptions(gathering_id) == [as_address]
    assert await stored_exception() == dict(zip(DESTINATION_COLUMNS, (None, "2 Side St", None, None, None)))

    await repo.upsert_occurrence_exception(publication_id=gathering_id, fellowship_id=committed.fellowship_id, exception=as_link)
    await repo.upsert_occurrence_exception(publication_id=gathering_id, fellowship_id=committed.fellowship_id, exception=cancelled)
    await committed.session.commit()
    assert await stored_exception() == dict.fromkeys(DESTINATION_COLUMNS)
    with pytest.raises(asyncpg.CheckViolationError):
        await committed.session.fetchval(
            "UPDATE fellowship.gathering_occurrence_exception SET destination_name = 'Hall', destination_map_url = $2 WHERE publication_id = $1 RETURNING id",
            gathering_id,
            APPLE_LINK,
        )


@pytest.mark.asyncio
async def test_next_start_order_batches_rules_and_exceptions_on_real_postgres(committed) -> None:
    """ROO-228 persistence seam: batch rule/exception loading and upcoming-first paging on PostgreSQL."""
    missing = await committed.session.fetchval(
        "SELECT to_regclass('fellowship.gathering_rule_version') IS NULL OR to_regclass('fellowship.gathering_occurrence_exception') IS NULL"
    )
    if missing:
        pytest.skip("ROO-137 schema is not migrated yet (docs/migrations/roo-137-gathering-occurrence-changes-checklist.md)")

    from portal.application.fellowship.commands import OccurrenceChangeCommand

    owner = await committed.fellowship_with_owner()
    # Past one-time (excluded), far one-time (2099-07-04), and a Regular Friday gathering.
    await as_request(committed, organize(committed, owner, one_time(start_date=date(2020, 1, 1))))
    far_id = await as_request(committed, organize(committed, owner, one_time(start_date=date(2099, 7, 4), start_time=time(10, 0))))
    regular_id = await as_request(committed, organize(committed, owner, weekly(weekday="friday", start_time=time(19, 30))))

    # Reschedule one future Friday occurrence so batch exception loading is exercised end-to-end.
    async def list_next(services):
        return await services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, kind="gathering", order="next_start")
        )

    before = await as_request(committed, list_next)
    assert [item.id for item in before.items] == [regular_id, far_id]
    assert before.items[0].gathering is not None and before.items[0].gathering.next_start is not None
    first_friday = before.items[0].gathering.next_start.start_date

    async def cancel_first(services):
        await services.publications.apply_occurrence_change(
            auth_user_id=owner.auth_user_id,
            command=OccurrenceChangeCommand(fellowship_id=committed.fellowship_id, publication_id=regular_id, original_date=first_friday, action="cancel"),
        )

    await as_request(committed, cancel_first)
    after = await as_request(committed, list_next)
    assert [item.id for item in after.items] == [regular_id, far_id]
    assert after.items[0].gathering is not None and after.items[0].gathering.next_start is not None
    assert after.items[0].gathering.next_start.start_date > first_friday
