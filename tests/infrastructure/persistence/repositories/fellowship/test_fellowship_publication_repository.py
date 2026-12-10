"""Publications on real PostgreSQL (ROO-131): the list SQL agrees with the read rule, and the schema keeps audiences in one Fellowship.

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio

from portal.application.fellowship.commands import (
    EditPublicationCommand,
    GatheringCommand,
    GatheringDestinationCommand,
    IssueInvitationCommand,
    JoinByInvitationCommand,
    PublicationListQuery,
    PublicPublicationListQuery,
    PublishCommand,
    TransferGroupMemberCommand,
)
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.persistence.repositories.app.end_user_repository import PreferencesRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import (
    open_session_or_skip,
    skip_unless_fellowship_description,
    skip_unless_gathering_map_links,
    skip_unless_invitation_name,
)
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    if await session.fetchval("SELECT to_regclass('fellowship.publication') IS NULL OR to_regclass('fellowship.publication_audience_group') IS NULL"):
        await session.close()
        pytest.skip("ROO-131 tables are not migrated yet (docs/migrations/roo-131-fellowship-publications-checklist.md)")
    if await session.fetchval("SELECT to_regclass('fellowship.publication_comment') IS NULL OR to_regclass('fellowship.publication_prayer') IS NULL"):
        await session.close()
        pytest.skip("The publication reads need the ROO-133 schema (docs/migrations/roo-133-fellowship-prayer-comments-checklist.md)")
    if not await session.fetchval(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'fellowship' AND table_name = 'publication' AND column_name = 'visibility')"
    ):
        await session.close()
        pytest.skip("The publication reads need the ROO-139 visibility column (docs/migrations/roo-139-public-publications-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


async def as_request(committed: Committed, call):
    """Run one request on its own connection; return the result or the API error code."""
    session = await open_session_or_skip()
    end_users = EndUsers(committed.end_users)
    fellowships, groups = FellowshipRepository(session), FellowshipGroupRepository(session)
    admission = FellowshipAdmissionRepository(session)
    capacity = StubCapacitySettings()
    services = SimpleNamespace(
        groups=FellowshipGroupService(end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=capacity),
        publications=FellowshipPublicationService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            publication_repository=FellowshipPublicationRepository(session),
            map_link_destinations_enabled=True,
        ),
        departures=FellowshipDepartureService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            admission_repository=admission,
            primary_fellowship_store=PrimaryFellowshipStore(PreferencesRepository(session)),
        ),
        admission=FellowshipAdmissionService(
            end_user_repository=end_users, fellowship_repository=fellowships, admission_repository=admission, capacity_settings=capacity
        ),
    )
    try:
        try:
            outcome = await call(services)
        except ApiBaseException as error:
            outcome = error.error_code
        await session.commit()
        return outcome
    finally:
        await session.close()


async def grouped(committed: Committed, owner: EndUser, leader: EndUser, *members: EndUser, name: str) -> UUID:
    from portal.application.fellowship.commands import AssignGroupMemberCommand, CreateGroupCommand

    async def call(services):
        group = await services.groups.create_group(
            auth_user_id=owner.auth_user_id, command=CreateGroupCommand(fellowship_id=committed.fellowship_id, name=name, leader_user_id=leader.id)
        )
        for member in members:
            command = AssignGroupMemberCommand(fellowship_id=committed.fellowship_id, group_id=group.id, user_id=member.id)
            await services.groups.assign_member(auth_user_id=owner.auth_user_id, command=command)
        return group.id

    return await as_request(committed, call)


WEEKLY = GatheringCommand(
    schedule="regular",
    time_zone="Asia/Taipei",
    weekday="friday",
    start_time="19:30",
    format="in_person",
    destination=GatheringDestinationCommand(address="1 Main St, Taipei"),
)


def publish(committed: Committed, author: EndUser, *, kind: str = "post", groups=(), lesson_date=None, visibility: str = "internal"):
    async def call(services):
        command = PublishCommand(
            fellowship_id=committed.fellowship_id,
            kind=kind,
            title="Friday fellowship" if kind == "gathering" else None,
            body=f"{kind} by {author.id}",
            lesson_date=lesson_date,
            audience_scope="groups" if groups else "fellowship",
            audience_group_ids=list(groups),
            visibility=visibility,
            gathering=WEEKLY if kind == "gathering" else None,
        )
        return (await services.publications.publish(auth_user_id=author.auth_user_id, command=command)).id

    return call


async def visible_to(committed: Committed, reader: EndUser) -> set[UUID]:
    """Ids the list returns; each one must also pass the detail read, which applies the domain rule."""

    async def call(services):
        page = await services.publications.list_publications(
            auth_user_id=reader.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, page_size=100)
        )
        for item in page.items:
            await services.publications.get_publication(auth_user_id=reader.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=item.id)
        assert page.total == len(page.items)
        return {item.id for item in page.items}

    return await as_request(committed, call)


async def feed_ids(committed: Committed, reader: EndUser, **filters) -> list[UUID]:
    async def call(services):
        page = await services.publications.list_publications(
            auth_user_id=reader.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, page_size=100, **filters)
        )
        assert page.total == len(page.items)
        return [item.id for item in page.items]

    return await as_request(committed, call)


@pytest.mark.asyncio
async def test_scope_group_and_own_filters_apply_before_paging_on_postgres(committed) -> None:
    await skip_unless_gathering_map_links(committed.session)  # Gatherings read destination_map_url (ROO-236)
    owner = await committed.fellowship_with_owner()
    leader_a, member_a, leader_b, member_b = [await add_member(committed) for _ in range(4)]
    group_a = await grouped(committed, owner, leader_a, member_a, name="A")
    group_b = await grouped(committed, owner, leader_b, member_b, name="B")

    fellowship_post = await as_request(committed, publish(committed, member_a))
    group_a_post = await as_request(committed, publish(committed, leader_a, groups=[group_a]))
    group_b_post = await as_request(committed, publish(committed, leader_b, groups=[group_b]))
    mine = await as_request(committed, publish(committed, member_a, groups=[group_a]))
    prayer = await as_request(committed, publish(committed, member_a, kind="prayer", groups=[group_a]))
    notice = await as_request(committed, publish(committed, leader_a, kind="announcement", groups=[group_a]))
    gathering = await as_request(committed, publish(committed, leader_a, kind="gathering", groups=[group_a]))

    async def pin_notice(services):
        await services.publications.pin(auth_user_id=leader_a.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=notice)
        return "pinned"

    assert await as_request(committed, pin_notice) == "pinned"

    assert await feed_ids(committed, member_a, scope="fellowship") == [fellowship_post]
    assert set(await feed_ids(committed, member_a, scope="groups")) == {group_a_post, mine, prayer, notice, gathering}
    assert set(await feed_ids(committed, member_a, group_id=group_a)) == {group_a_post, mine, prayer, notice, gathering}
    assert await feed_ids(committed, member_a, group_id=group_b) == []
    assert set(await feed_ids(committed, member_a, own=True)) == {fellowship_post, mine, prayer}
    assert await feed_ids(committed, member_a, own=True, kind="prayer") == [prayer]
    assert await feed_ids(committed, member_a, scope="groups", pinned=True) == [notice]
    assert await feed_ids(committed, member_a, group_id=group_a, gathering_schedule="regular") == [gathering]

    async def paged(services):
        return await services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, scope="groups", page=1, page_size=1)
        )

    page = await as_request(committed, paged)
    assert page.total == 6 and page.total_pages == 6 and len(page.items) == 1
    assert group_b_post in await feed_ids(committed, owner, group_id=group_b)

    async def hide_and_withdraw(services):
        await services.publications.hide(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=prayer)
        await services.publications.withdraw(auth_user_id=member_a.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=mine)
        return "done"

    assert await as_request(committed, hide_and_withdraw) == "done"
    assert set(await feed_ids(committed, member_a, own=True)) == {fellowship_post, prayer}

    async def bad_scope(services):
        return await services.publications.list_publications(
            auth_user_id=member_a.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, scope="public")
        )

    assert await as_request(committed, bad_scope) == FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value

    async def fellowship_with_group(services):
        return await services.publications.list_publications(
            auth_user_id=member_a.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, scope="fellowship", group_id=group_a)
        )

    assert await as_request(committed, fellowship_with_group) == FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value

    async def unknown_group(services):
        return await services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, group_id=uuid4())
        )

    assert await as_request(committed, unknown_group) == FellowshipErrorCode.GROUP_NOT_FOUND.value


@pytest.mark.asyncio
async def test_own_and_group_filters_respect_transfer_and_rejoin_on_postgres(committed) -> None:
    await skip_unless_invitation_name(committed.session)
    owner = await committed.fellowship_with_owner()
    leader_a, member_a, leader_b, member_b = [await add_member(committed) for _ in range(4)]
    group_a = await grouped(committed, owner, leader_a, member_a, name="A")
    group_b = await grouped(committed, owner, leader_b, member_b, name="B")

    mine = await as_request(committed, publish(committed, member_a, kind="prayer", groups=[group_a]))
    theirs = await as_request(committed, publish(committed, leader_a, groups=[group_a]))

    async def transfer(services):
        command = TransferGroupMemberCommand(fellowship_id=committed.fellowship_id, user_id=member_a.id, group_id=group_b)
        return (await services.groups.transfer_member(auth_user_id=owner.auth_user_id, command=command)).group_id

    assert await as_request(committed, transfer) == group_b

    assert await feed_ids(committed, member_a, own=True) == [mine]
    assert await feed_ids(committed, member_a, group_id=group_a) == []
    assert theirs not in await feed_ids(committed, member_a, own=True)

    async def own_item(services):
        page = await services.publications.list_publications(
            auth_user_id=member_a.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, own=True)
        )
        return page.items[0]

    item = await as_request(committed, own_item)
    assert item.comment_count is None
    assert item.prayer is not None and item.prayer.prayer_count is None
    assert item.viewer.can_withdraw is True
    assert item.viewer.can_comment is False

    async def invite(services):
        command = IssueInvitationCommand(fellowship_id=committed.fellowship_id, admission_policy="direct", name="rejoin")
        return (await services.admission.issue_invitation(auth_user_id=owner.auth_user_id, command=command)).token

    token = await as_request(committed, invite)

    async def leave(services):
        await services.departures.leave_fellowship(auth_user_id=member_a.auth_user_id, fellowship_id=committed.fellowship_id)
        return "left"

    assert await as_request(committed, leave) == "left"

    async def join(services):
        command = JoinByInvitationCommand(token=token, covenant_accepted=True)
        return (await services.admission.join_by_invitation(auth_user_id=member_a.auth_user_id, command=command)).outcome.value

    assert await as_request(committed, join) == "admitted"
    assert await feed_ids(committed, member_a, own=True) == []

    async def archive(services):
        return (await services.groups.archive_group(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, group_id=group_a)).status.value

    assert await as_request(committed, archive) == "archived"
    assert theirs in await feed_ids(committed, owner, group_id=group_a)


@pytest.mark.asyncio
async def test_list_sql_returns_exactly_what_each_role_may_read(committed) -> None:
    owner = await committed.fellowship_with_owner()
    admin = await add_member(committed, role="admin")
    leader_a, member_a, leader_b, member_b, unassigned = [await add_member(committed) for _ in range(5)]
    group_a = await grouped(committed, owner, leader_a, member_a, name="A")
    group_b = await grouped(committed, owner, leader_b, member_b, name="B")

    wide = await as_request(committed, publish(committed, member_a, kind="share", lesson_date=date(2026, 11, 28)))
    only_a = await as_request(committed, publish(committed, member_a, groups=[group_a]))
    a_and_b = await as_request(committed, publish(committed, admin, kind="announcement", groups=[group_a, group_b]))
    only_b = await as_request(committed, publish(committed, leader_b, kind="announcement", groups=[group_b]))
    hidden = await as_request(committed, publish(committed, member_b))
    withdrawn = await as_request(committed, publish(committed, member_b, groups=[group_b]))

    async def moderate(services):
        await services.publications.hide(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=hidden)
        await services.publications.withdraw(auth_user_id=member_b.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=withdrawn)

    await as_request(committed, moderate)

    everything = {wide, only_a, a_and_b, only_b, hidden}
    assert await visible_to(committed, owner) == everything
    assert await visible_to(committed, admin) == everything
    assert await visible_to(committed, leader_a) == {wide, only_a, a_and_b}
    assert await visible_to(committed, member_a) == {wide, only_a, a_and_b}
    assert await visible_to(committed, leader_b) == {wide, a_and_b, only_b}
    assert await visible_to(committed, member_b) == {wide, a_and_b, only_b, hidden}
    assert await visible_to(committed, unassigned) == {wide}


@pytest.mark.asyncio
async def test_round_trip_keeps_audience_author_and_text_and_pins_first(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, member = await add_member(committed), await add_member(committed)
    group_id = await grouped(committed, owner, leader, member, name="A")
    older = await as_request(committed, publish(committed, owner, kind="announcement"))
    share = await as_request(committed, publish(committed, member, kind="share", groups=[group_id], lesson_date=date(2026, 11, 27)))

    async def call(services):
        await services.publications.pin(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=older)
        command = EditPublicationCommand(fellowship_id=committed.fellowship_id, publication_id=share, title="Psalm 23", body="Edited", lesson_date=None)
        edited = await services.publications.edit(auth_user_id=member.auth_user_id, command=command)
        page = await services.publications.list_publications(
            auth_user_id=member.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id)
        )
        pinned = await services.publications.list_publications(
            auth_user_id=member.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, pinned=True)
        )
        return edited, page, pinned

    edited, page, pinned = await as_request(committed, call)

    assert (edited.title, edited.body, edited.lesson_date, edited.edited_at is not None) == ("Psalm 23", "Edited", None, True)
    assert [group.id for group in edited.audience.groups] == [group_id]
    assert edited.author.user_id == member.id
    assert [item.id for item in page.items] == [older, share]
    assert [item.id for item in pinned.items] == [older] and pinned.items[0].is_pinned


@pytest.mark.asyncio
async def test_schema_refuses_an_audience_group_from_another_fellowship(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader = await add_member(committed)
    group_id = await grouped(committed, owner, leader, name="A")
    publication_id = await as_request(committed, publish(committed, owner))
    other_fellowship = await committed.session.fetchval(
        "INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Other', 'test', 'test') RETURNING id"
    )
    try:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await committed.session.fetchval(
                "INSERT INTO fellowship.publication_audience_group (publication_id, fellowship_id, group_id, created_by, updated_by)"
                " VALUES ($1, $2, $3, 'test', 'test') RETURNING id",
                publication_id,
                other_fellowship,
                group_id,
            )
    finally:
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", other_fellowship)
    with pytest.raises(asyncpg.CheckViolationError):
        await committed.session.fetchval("UPDATE fellowship.publication SET lesson_date = '2026-11-28' WHERE id = $1 RETURNING id", publication_id)


@pytest.mark.asyncio
async def test_a_publication_never_lands_in_a_group_archived_concurrently(committed) -> None:
    owner = await committed.fellowship_with_owner()
    for attempt in range(4):
        leader, member = await add_member(committed), await add_member(committed)
        group_id = await grouped(committed, owner, leader, member, name=f"G{attempt}")

        def archive(services):
            return services.groups.archive_group(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, group_id=group_id)

        archived, published = await asyncio.gather(as_request(committed, archive), as_request(committed, publish(committed, member, groups=[group_id])))

        assert archived.status.value == "archived"
        late = await committed.session.fetchval(
            "SELECT count(*) FROM fellowship.publication p JOIN fellowship.publication_audience_group ag ON ag.publication_id = p.id"
            " JOIN fellowship.\"group\" g ON g.id = ag.group_id WHERE g.id = $1 AND p.created_at > g.archived_at",
            group_id,
        )
        assert late == 0
        assert published == FellowshipErrorCode.GROUP_ARCHIVED.value or isinstance(published, UUID)


@pytest.mark.asyncio
async def test_unknown_publication_ids_are_not_found(committed) -> None:
    owner = await committed.fellowship_with_owner()

    async def call(services):
        return await services.publications.get_publication(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=uuid4())

    assert await as_request(committed, call) == FellowshipErrorCode.PUBLICATION_NOT_FOUND.value


@pytest.mark.asyncio
async def test_public_list_sql_returns_exactly_the_active_public_publications(committed) -> None:
    await skip_unless_gathering_map_links(committed.session)  # Gatherings read destination_map_url (ROO-236)
    owner = await committed.fellowship_with_owner()
    admin = await add_member(committed, role="admin")
    leader, member = await add_member(committed), await add_member(committed)
    group_a = await grouped(committed, owner, leader, member, name="A")

    public_post = await as_request(committed, publish(committed, owner, visibility="public"))
    public_gathering = await as_request(committed, publish(committed, admin, kind="gathering", visibility="public"))
    hidden = await as_request(committed, publish(committed, admin, kind="announcement", visibility="public"))
    withdrawn = await as_request(committed, publish(committed, owner, visibility="public"))
    await as_request(committed, publish(committed, owner))
    await as_request(committed, publish(committed, owner, groups=[group_a]))
    await as_request(committed, publish(committed, member, kind="prayer"))

    async def moderate(services):
        await services.publications.hide(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=hidden)
        await services.publications.withdraw(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=withdrawn)

    await as_request(committed, moderate)

    async def read(services):
        page = await services.publications.list_public_publications(query=PublicPublicationListQuery(fellowship_id=committed.fellowship_id, page_size=100))
        regular = await services.publications.list_public_publications(
            query=PublicPublicationListQuery(fellowship_id=committed.fellowship_id, gathering_schedule="regular")
        )
        details = [await services.publications.get_public_publication(fellowship_id=committed.fellowship_id, publication_id=item.id) for item in page.items]
        return page, regular, details

    page, regular, details = await as_request(committed, read)

    assert {item.id for item in page.items} == {public_post, public_gathering} and page.total == 2
    assert [item.id for item in regular.items] == [public_gathering]
    assert [item.model_dump() for item in details] == [item.model_dump() for item in page.items]
    for publication_id in (hidden, withdrawn):

        async def call(services, publication_id=publication_id):
            return await services.publications.get_public_publication(fellowship_id=committed.fellowship_id, publication_id=publication_id)

        assert await as_request(committed, call) == FellowshipErrorCode.PUBLICATION_NOT_FOUND.value


@pytest.mark.asyncio
async def test_schema_refuses_public_prayer_share_or_group_audience_rows(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader = await add_member(committed)
    group_a = await grouped(committed, owner, leader, name="A")
    prayer = await as_request(committed, publish(committed, owner, kind="prayer"))
    share = await as_request(committed, publish(committed, owner, kind="share"))
    grouped_post = await as_request(committed, publish(committed, owner, groups=[group_a]))
    internal_post = await as_request(committed, publish(committed, owner))

    for publication_id in (prayer, share, grouped_post):
        with pytest.raises(asyncpg.CheckViolationError):
            await committed.session.fetchval("UPDATE fellowship.publication SET visibility = 'public' WHERE id = $1 RETURNING id", publication_id)
    with pytest.raises(asyncpg.CheckViolationError):
        await committed.session.fetchval("UPDATE fellowship.publication SET visibility = 'everyone' WHERE id = $1 RETURNING id", internal_post)
    assert await committed.session.fetchval("SELECT visibility FROM fellowship.publication WHERE id = $1", internal_post) == "internal"
