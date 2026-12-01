"""Prayer and comments on real PostgreSQL (ROO-133): persisted uniqueness, counts, outcomes, and archive races.

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio

from portal.application.fellowship.commands import AddCommentCommand, CommentListQuery, PublicationListQuery, UpdatePrayerOutcomeCommand
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, PrayerOutcome
from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_publication_repository import as_request, grouped, publish


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    missing = await session.fetchval(
        "SELECT to_regclass('fellowship.publication_comment') IS NULL OR to_regclass('fellowship.publication_prayer') IS NULL"
        " OR NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'fellowship' AND table_name = 'publication'"
        " AND column_name = 'prayer_outcome')"
    )
    if missing:
        await session.close()
        pytest.skip("ROO-133 schema is not migrated yet (docs/migrations/roo-133-fellowship-prayer-comments-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


def pray(committed: Committed, person: EndUser, publication_id: UUID):
    async def call(services):
        result = await services.publications.pray(auth_user_id=person.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=publication_id)
        return result.prayer.prayer_count

    return call


def comment(committed: Committed, person: EndUser, publication_id: UUID, body: str = "Praying with you"):
    async def call(services):
        command = AddCommentCommand(fellowship_id=committed.fellowship_id, publication_id=publication_id, body=body)
        return (await services.publications.add_comment(auth_user_id=person.auth_user_id, command=command)).id

    return call


async def prayer_rows(committed: Committed, publication_id: UUID) -> int:
    return await committed.session.fetchval("SELECT count(*) FROM fellowship.publication_prayer WHERE publication_id = $1", publication_id)


@pytest.mark.asyncio
async def test_concurrent_and_repeated_prayer_persists_one_row_per_person(committed) -> None:
    owner = await committed.fellowship_with_owner()
    author, friend = await add_member(committed), await add_member(committed)
    request = await as_request(committed, publish(committed, author, kind="prayer"))

    counts = await asyncio.gather(*(as_request(committed, pray(committed, friend, request)) for _ in range(6)))
    await as_request(committed, pray(committed, friend, request))
    await as_request(committed, pray(committed, owner, request))

    assert set(counts) == {1}
    assert await prayer_rows(committed, request) == 2

    async def read(services):
        detail = await services.publications.get_publication(auth_user_id=friend.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=request)
        page = await services.publications.list_publications(
            auth_user_id=author.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, kind="prayer")
        )
        return detail, page

    detail, page = await as_request(committed, read)
    assert (detail.prayer.prayer_count, detail.viewer.has_prayed, detail.viewer.can_pray) == (2, True, False)
    assert [(item.id, item.prayer.prayer_count, item.viewer.has_prayed) for item in page.items] == [(request, 2, False)]


@pytest.mark.asyncio
async def test_the_database_itself_refuses_a_second_prayer_from_the_same_person(committed) -> None:
    await committed.fellowship_with_owner()
    author, friend = await add_member(committed), await add_member(committed)
    request = await as_request(committed, publish(committed, author, kind="prayer"))

    async def add_without_the_service():
        session = await open_session_or_skip()
        try:
            await FellowshipPublicationRepository(session).add_prayer(publication_id=request, user_id=friend.id)
            await session.commit()
        finally:
            await session.close()

    await asyncio.gather(*(add_without_the_service() for _ in range(6)))

    assert await prayer_rows(committed, request) == 1
    with pytest.raises(asyncpg.UniqueViolationError):
        await committed.session.fetchval(
            "INSERT INTO fellowship.publication_prayer (publication_id, user_id, created_by, updated_by) VALUES ($1, $2, 'test', 'test') RETURNING id",
            request,
            friend.id,
        )


@pytest.mark.asyncio
async def test_outcome_round_trip_and_schema_checks(committed) -> None:
    await committed.fellowship_with_owner()
    author = await add_member(committed)
    request = await as_request(committed, publish(committed, author, kind="prayer"))
    post = await as_request(committed, publish(committed, author))

    def outcome(value: str, note: str | None = None):
        async def call(services):
            command = UpdatePrayerOutcomeCommand(fellowship_id=committed.fellowship_id, publication_id=request, outcome=value, answer_note=note)
            return (await services.publications.update_prayer_outcome(auth_user_id=author.auth_user_id, command=command)).prayer

        return call

    answered = await as_request(committed, outcome("answered", "Healed"))
    reopened = await as_request(committed, outcome("ongoing"))

    assert (answered.outcome, answered.answer_note, answered.answered_at is not None) == (PrayerOutcome.ANSWERED, "Healed", True)
    assert (reopened.outcome, reopened.answered_at, reopened.answer_note) == (PrayerOutcome.ONGOING, None, None)
    for statement, publication_id in (
        ("UPDATE fellowship.publication SET prayer_outcome = 'ongoing' WHERE id = $1 RETURNING id", post),
        ("UPDATE fellowship.publication SET prayer_outcome = NULL WHERE id = $1 RETURNING id", request),
        ("UPDATE fellowship.publication SET prayer_outcome = 'answered' WHERE id = $1 RETURNING id", request),
        ("UPDATE fellowship.publication SET answer_note = 'x' WHERE id = $1 RETURNING id", request),
        ("UPDATE fellowship.publication SET prayer_outcome = 'withdrawn' WHERE id = $1 RETURNING id", request),
    ):
        with pytest.raises(asyncpg.CheckViolationError):
            await committed.session.fetchval(statement, publication_id)


@pytest.mark.asyncio
async def test_comments_round_trip_with_counts_and_withdrawal(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, member, outsider = await add_member(committed), await add_member(committed), await add_member(committed)
    group_id = await grouped(committed, owner, leader, member, name="A")
    request = await as_request(committed, publish(committed, member, kind="prayer", groups=[group_id]))

    first = await as_request(committed, comment(committed, leader, request, "First"))
    second = await as_request(committed, comment(committed, owner, request, "Second"))
    assert await as_request(committed, comment(committed, outsider, request)) == FellowshipErrorCode.PUBLICATION_NOT_FOUND.value

    async def withdraw(services):
        await services.publications.withdraw_comment(
            auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=request, comment_id=second
        )

    async def read(services):
        thread = await services.publications.list_comments(
            auth_user_id=member.auth_user_id, query=CommentListQuery(fellowship_id=committed.fellowship_id, publication_id=request)
        )
        page = await services.publications.list_publications(
            auth_user_id=leader.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id)
        )
        return thread, page

    thread, page = await as_request(committed, read)
    assert [(item.id, item.body) for item in thread.items] == [(first, "First"), (second, "Second")]
    assert thread.items[0].author.user_id == leader.id
    assert page.items[0].comment_count == 2

    await as_request(committed, withdraw)
    thread, page = await as_request(committed, read)
    assert [item.id for item in thread.items] == [first] and thread.total == 1
    assert page.items[0].comment_count == 1
    status = await committed.session.fetchval("SELECT status FROM fellowship.publication_comment WHERE id = $1", second)
    assert status == "withdrawn"


@pytest.mark.asyncio
async def test_schema_keeps_comments_in_their_publications_fellowship(committed) -> None:
    await committed.fellowship_with_owner()
    author = await add_member(committed)
    publication_id = await as_request(committed, publish(committed, author))
    other_fellowship = await committed.session.fetchval(
        "INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Other', 'test', 'test') RETURNING id"
    )
    try:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await committed.session.fetchval(
                "INSERT INTO fellowship.publication_comment (publication_id, fellowship_id, author_user_id, body, created_by, updated_by)"
                " VALUES ($1, $2, $3, 'x', 'test', 'test') RETURNING id",
                publication_id,
                other_fellowship,
                author.id,
            )
    finally:
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", other_fellowship)


@pytest.mark.asyncio
async def test_deleting_an_end_user_deletes_their_comments_and_prayer(committed) -> None:
    await committed.fellowship_with_owner()
    author, friend = await add_member(committed), await add_member(committed)
    request = await as_request(committed, publish(committed, author, kind="prayer"))
    await as_request(committed, pray(committed, friend, request))
    comment_id = await as_request(committed, comment(committed, friend, request))

    await committed.session.fetchval("DELETE FROM fellowship.membership WHERE user_id = $1 RETURNING id", friend.id)
    await committed.session.fetchval('DELETE FROM app."user" WHERE id = $1 RETURNING id', friend.id)

    assert await prayer_rows(committed, request) == 0
    assert await committed.session.fetchval("SELECT count(*) FROM fellowship.publication_comment WHERE id = $1", comment_id) == 0


@pytest.mark.asyncio
async def test_no_comment_or_prayer_lands_after_a_concurrent_archive(committed) -> None:
    owner = await committed.fellowship_with_owner()
    for attempt in range(4):
        leader, member = await add_member(committed), await add_member(committed)
        group_id = await grouped(committed, owner, leader, member, name=f"G{attempt}")
        request = await as_request(committed, publish(committed, member, kind="prayer", groups=[group_id]))

        def archive(services):
            return services.groups.archive_group(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, group_id=group_id)

        _, commented, prayed = await asyncio.gather(
            as_request(committed, archive), as_request(committed, comment(committed, leader, request)), as_request(committed, pray(committed, leader, request))
        )

        archived_at = 'SELECT archived_at FROM fellowship."group" WHERE id = $2'
        late_comments = await committed.session.fetchval(
            f"SELECT count(*) FROM fellowship.publication_comment WHERE publication_id = $1 AND created_at > ({archived_at})", request, group_id
        )
        late_prayers = await committed.session.fetchval(
            f"SELECT count(*) FROM fellowship.publication_prayer WHERE publication_id = $1 AND created_at > ({archived_at})", request, group_id
        )
        assert (late_comments, late_prayers) == (0, 0)
        # The archive releases the leader, so a request that loses the race no longer reads the Group's content at all.
        assert commented in (FellowshipErrorCode.PUBLICATION_NOT_FOUND.value, FellowshipErrorCode.GROUP_ARCHIVED.value) or isinstance(commented, UUID)
        assert prayed in (FellowshipErrorCode.PUBLICATION_NOT_FOUND.value, FellowshipErrorCode.GROUP_ARCHIVED.value, 1)


@pytest.mark.asyncio
async def test_unknown_comment_ids_are_not_found(committed) -> None:
    owner = await committed.fellowship_with_owner()
    publication_id = await as_request(committed, publish(committed, owner))

    async def call(services):
        return await services.publications.withdraw_comment(
            auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, publication_id=publication_id, comment_id=uuid4()
        )

    assert await as_request(committed, call) == FellowshipErrorCode.COMMENT_NOT_FOUND.value
