"""End-user account deletion on real PostgreSQL (ROO-148): what is removed, what the community keeps, and the guards.

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.fellowship.commands import CreateFellowshipCommand, CreateGroupCommand, PublicationListQuery
from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.fellowship.fellowship_service import FellowshipService
from portal.domain.app.constants import AccountErrorCode
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException, UnauthorizedException
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.persistence.repositories.app.account_deletion_repository import AccountDeletionRepository
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository, PreferencesRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_care_repository import FellowshipCareRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description, skip_unless_gathering_map_links
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_care_concurrency import submit, track
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_gathering_repository import answer, one_time, organize
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member, assign, change_role, transfer
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_prayer_comment_repository import comment, pray
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_publication_repository import publish


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    if await session.fetchval("SELECT to_regclass('fellowship.report') IS NULL"):
        await session.close()
        pytest.skip("Fellowship schema is not migrated to ROO-145 yet (docs/migrations/roo-145-fellowship-reports-checklist.md)")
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
    end_users = EndUserRepository(session)
    fellowships, groups = FellowshipRepository(session), FellowshipGroupRepository(session)
    services = SimpleNamespace(
        groups=FellowshipGroupService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=StubCapacitySettings()
        ),
        publications=FellowshipPublicationService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            publication_repository=FellowshipPublicationRepository(session),
        ),
        care=FellowshipCareService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, care_repository=FellowshipCareRepository(session)
        ),
        fellowships=FellowshipService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            capacity_settings=StubCapacitySettings(),
            primary_fellowship_store=PrimaryFellowshipStore(PreferencesRepository(session)),
        ),
        accounts=AccountDeletionService(
            end_user_repository=end_users, fellowship_repository=fellowships, deletion_repository=AccountDeletionRepository(session)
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


def delete_account(person: EndUser):
    async def call(services):
        await services.accounts.delete_account(auth_user_id=person.auth_user_id)
        return "deleted"

    return call


def delete_account_returning_awaiting(person: EndUser):
    async def call(services):
        return [item.group_id for item in await services.accounts.delete_account(auth_user_id=person.auth_user_id)]

    return call


def delete_account_or_unauthorized(person: EndUser):
    async def call(services):
        try:
            await services.accounts.delete_account(auth_user_id=person.auth_user_id)
        except UnauthorizedException:
            return "unauthorized"
        return "deleted"

    return call


def impact(person: EndUser):
    async def call(services):
        return await services.accounts.get_deletion_impact(auth_user_id=person.auth_user_id)

    return call


def create_group(committed: Committed, manager: EndUser, leader: EndUser, name: str = "A"):
    async def call(services):
        command = CreateGroupCommand(fellowship_id=committed.fellowship_id, name=name, leader_user_id=leader.id)
        return (await services.groups.create_group(auth_user_id=manager.auth_user_id, command=command)).id

    return call


async def count(committed: Committed, sql: str, *args) -> int:
    return await committed.session.fetchval(f"SELECT count(*) FROM {sql}", *args)


@pytest.mark.asyncio
async def test_deleting_a_member_removes_personal_data_and_keeps_announcements_and_gatherings(committed) -> None:
    await skip_unless_gathering_map_links(committed.session)  # Gatherings read destination_map_url (ROO-236)
    owner = await committed.fellowship_with_owner()
    leaving, staying = await add_member(committed, "admin"), await add_member(committed)
    post = await as_request(committed, publish(committed, leaving, kind="post"))
    share = await as_request(committed, publish(committed, leaving, kind="share"))
    prayer = await as_request(committed, publish(committed, leaving, kind="prayer"))
    announcement = await as_request(committed, publish(committed, leaving, kind="announcement"))
    gathering = await as_request(committed, organize(committed, leaving, one_time()))
    owners_prayer = await as_request(committed, publish(committed, owner, kind="prayer"))
    await as_request(committed, comment(committed, leaving, owners_prayer))
    kept_comment = await as_request(committed, comment(committed, staying, announcement))
    await as_request(committed, pray(committed, leaving, owners_prayer))
    await as_request(committed, answer(committed, leaving, gathering, "attending"))
    await as_request(committed, answer(committed, staying, gathering, "attending"))
    await as_request(committed, submit(leaving, committed.fellowship_id))
    await as_request(committed, track(owner, committed.fellowship_id, leaving, "following_up"))
    await committed.session.fetchval(
        "INSERT INTO app.user_preferences (user_id, display_name, primary_fellowship_id, created_by, updated_by)"
        " VALUES ($1, 'Leaving', $2, 'test', 'test') RETURNING id",
        leaving.id,
        committed.fellowship_id,
    )
    await committed.session.fetchval(
        "INSERT INTO push.device (device_key, token, platform, end_user_id, created_by, updated_by)"
        " VALUES ($1, 'fcm-token', 'ios', $2, 'test', 'test') RETURNING id",
        f"key-{leaving.id}",
        leaving.id,
    )

    await committed.session.fetchval(
        "INSERT INTO fellowship.notification_preference (membership_id, paused, created_by, updated_by)"
        " SELECT id, true, 'test', 'test' FROM fellowship.membership WHERE user_id = $1 RETURNING id",
        leaving.id,
    )
    await committed.session.fetchval("INSERT INTO devotion.lesson_notes (user_id, date, body) VALUES ($1, current_date, 'private') RETURNING id", leaving.id)
    await committed.session.fetchval(
        "INSERT INTO push.notification (end_user_id, category, title, body) VALUES ($1, 'test', 't', 'b') RETURNING id", leaving.id
    )
    await committed.session.fetchval(
        "INSERT INTO auth.identity_link (user_id, provider, provider_subject, created_by, updated_by) VALUES ($1, 'google', $2, 'test', 'test') RETURNING id",
        leaving.auth_user_id,
        f"subject-{leaving.id}",
    )

    assert await as_request(committed, delete_account(leaving)) == "deleted"

    assert await count(committed, "fellowship.publication WHERE id = ANY($1::uuid[])", [post, share, prayer]) == 0
    retained = await committed.session.fetch(
        "SELECT id, author_user_id, author_membership_id, status FROM fellowship.publication WHERE id = ANY($1::uuid[]) ORDER BY kind",
        [announcement, gathering],
    )
    assert [(row["id"], row["author_user_id"], row["author_membership_id"], row["status"]) for row in retained] == [
        (announcement, None, None, "active"),
        (gathering, None, None, "active"),
    ]
    assert await count(committed, "fellowship.publication_comment WHERE fellowship_id = $1", committed.fellowship_id) == 1
    assert await committed.session.fetchval("SELECT id FROM fellowship.publication_comment WHERE fellowship_id = $1", committed.fellowship_id) == kept_comment
    assert await count(committed, "fellowship.publication_prayer WHERE publication_id = $1", owners_prayer) == 0
    assert await count(committed, "fellowship.gathering_rsvp WHERE publication_id = $1", gathering) == 1
    assert await count(committed, "fellowship.membership WHERE user_id = $1", leaving.id) == 0
    assert await count(committed, "fellowship.care_request c JOIN fellowship.membership m ON m.id = c.membership_id WHERE m.user_id = $1", leaving.id) == 0
    assert await count(committed, "fellowship.care_tracking t JOIN fellowship.membership m ON m.id = t.membership_id WHERE m.user_id = $1", leaving.id) == 0
    assert (
        await count(committed, "fellowship.notification_preference p JOIN fellowship.membership m ON m.id = p.membership_id WHERE m.user_id = $1", leaving.id)
        == 0
    )
    assert await count(committed, "devotion.lesson_notes WHERE user_id = $1", leaving.id) == 0
    assert await count(committed, "push.notification WHERE end_user_id = $1", leaving.id) == 0
    assert await count(committed, "auth.identity_link WHERE user_id = $1", leaving.auth_user_id) == 0
    assert await count(committed, "app.user_preferences WHERE user_id = $1", leaving.id) == 0
    assert await count(committed, "push.device WHERE end_user_id = $1", leaving.id) == 0
    assert await count(committed, 'app."user" WHERE id = $1', leaving.id) == 0
    assert await count(committed, 'auth."user" WHERE id = $1', leaving.auth_user_id) == 0

    async def owner_reads(services):
        page = await services.publications.list_publications(
            auth_user_id=owner.auth_user_id, query=PublicationListQuery(fellowship_id=committed.fellowship_id, page_size=100)
        )
        return {item.id: item.author for item in page.items}

    authors = await as_request(committed, owner_reads)
    # Retained records keep their audience; the author is gone, and the App shows the deleted-account label.
    assert authors == {announcement: None, gathering: None, owners_prayer: authors[owners_prayer]}
    assert authors[owners_prayer] is not None and authors[owners_prayer].user_id == owner.id


@pytest.mark.asyncio
async def test_an_owner_is_refused_until_ownership_is_transferred_and_the_refusal_writes_nothing(committed) -> None:
    owner = await committed.fellowship_with_owner()
    successor = await add_member(committed, "admin")
    post = await as_request(committed, publish(committed, owner, kind="post"))

    before = await as_request(committed, impact(owner))
    assert before.can_delete is False
    assert [(item.id, item.name) for item in before.owned_fellowships] == [(committed.fellowship_id, "Race")]
    assert (before.contributions.posts, before.contributions.announcements) == (1, 0)

    assert await as_request(committed, delete_account(owner)) == AccountErrorCode.OWNS_FELLOWSHIPS.value
    assert await count(committed, "fellowship.publication WHERE id = $1", post) == 1
    assert await count(committed, 'app."user" WHERE id = $1', owner.id) == 1

    await as_request(committed, lambda services: transfer(owner, committed.fellowship_id, successor)(services.groups))
    assert (await as_request(committed, impact(owner))).can_delete is True
    assert await as_request(committed, delete_account(owner)) == "deleted"
    assert await count(committed, 'app."user" WHERE id = $1', owner.id) == 0
    assert await count(committed, "fellowship.membership WHERE fellowship_id = $1 AND role = 'owner' AND is_deleted = false", committed.fellowship_id) == 1


@pytest.mark.asyncio
async def test_the_last_group_leader_may_delete_and_the_group_stays_operating_awaiting_a_leader(committed) -> None:
    owner = await committed.fellowship_with_owner()
    leader, member, co_leader = await add_member(committed), await add_member(committed), await add_member(committed)
    solo = await as_request(committed, create_group(committed, owner, leader, "Solo"))
    shared = await as_request(committed, create_group(committed, owner, co_leader, "Shared"))
    await as_request(committed, lambda services: assign(owner, committed.fellowship_id, solo, member)(services.groups))

    assert [(item.group_id, item.group_name) for item in (await as_request(committed, impact(leader))).groups_awaiting_leader] == [(solo, "Solo")]
    assert (await as_request(committed, impact(co_leader))).groups_awaiting_leader[0].group_id == shared

    assert await as_request(committed, delete_account_returning_awaiting(leader)) == [solo]

    async def groups(services):
        listing = await services.groups.list_groups(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, name=None, status=None)
        return {item.id: (item.status.value, item.member_count, item.awaiting_group_leader) for item in listing.items}

    assert (await as_request(committed, groups))[solo] == ("active", 1, True)
    # Ordinary role changes still refuse to remove a last leader; the exception is account deletion only.
    outcome = await as_request(committed, lambda services: change_role(owner, committed.fellowship_id, co_leader, "member")(services.groups))
    assert outcome == FellowshipErrorCode.LAST_GROUP_LEADER.value


@pytest.mark.asyncio
async def test_a_shared_admin_credential_survives_and_only_the_end_user_goes(committed) -> None:
    await committed.fellowship_with_owner()
    person = await add_member(committed)
    await committed.session.fetchval('UPDATE auth."user" SET is_admin = true WHERE id = $1 RETURNING id', person.auth_user_id)
    family_id, other_family_id = uuid4(), uuid4()
    for family in (family_id, other_family_id):
        await committed.session.fetchval(
            "INSERT INTO auth.refresh_token (user_id, family_id, token_hash, expires_at, created_by, updated_by)"
            " VALUES ($1, $2, $3, now() + interval '1 day', 'test', 'test') RETURNING id",
            person.auth_user_id,
            family,
            f"hash-{family}",
        )

    async def delete_in_session(services):
        await services.accounts.delete_account(auth_user_id=person.auth_user_id, session_family_id=family_id)
        return "deleted"

    assert await as_request(committed, delete_in_session) == "deleted"

    assert await count(committed, 'app."user" WHERE id = $1', person.id) == 0
    assert await count(committed, "fellowship.membership WHERE user_id = $1", person.id) == 0
    assert await count(committed, 'auth."user" WHERE id = $1 AND is_admin = true', person.auth_user_id) == 1
    revoked = await committed.session.fetch(
        "SELECT family_id, revoked_at IS NOT NULL AS revoked FROM auth.refresh_token WHERE user_id = $1", person.auth_user_id
    )
    assert {row["family_id"]: row["revoked"] for row in revoked} == {family_id: True, other_family_id: False}
    # Without an End user the credential no longer reaches the App: a repeat is unauthenticated, not a second deletion.
    assert await as_request(committed, delete_account_or_unauthorized(person)) == "unauthorized"


@pytest.mark.asyncio
async def test_a_concurrent_ownership_transfer_to_the_deleting_person_cannot_leave_a_fellowship_without_an_owner(committed) -> None:
    for _ in range(5):
        owner = await committed.fellowship_with_owner()
        successor = await add_member(committed, "admin")

        outcomes = await asyncio.gather(
            as_request(committed, lambda services: transfer(owner, committed.fellowship_id, successor)(services.groups)),
            as_request(committed, delete_account(successor)),
        )

        owners = await committed.session.fetch(
            "SELECT user_id FROM fellowship.membership WHERE fellowship_id = $1 AND role = 'owner' AND is_deleted = false", committed.fellowship_id
        )
        assert len(owners) == 1
        if outcomes[1] == "deleted":
            assert owners[0]["user_id"] == owner.id
        else:
            assert outcomes[1] == AccountErrorCode.OWNS_FELLOWSHIPS.value and owners[0]["user_id"] == successor.id
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", committed.fellowship_id)
        committed.fellowship_id = None


@pytest.mark.asyncio
async def test_a_fellowship_created_while_its_owner_deletes_their_account_never_lands_ownerless(committed) -> None:
    await committed.fellowship_with_owner()
    created_names: list[str] = []
    try:
        for _ in range(5):
            person = await add_member(committed)
            name = f"Race {person.id}"
            created_names.append(name)

            async def create(services, person=person, name=name):
                return await services.fellowships.create_fellowship(
                    auth_user_id=person.auth_user_id, command=CreateFellowshipCommand(name=name, covenant_accepted=True)
                )

            outcomes = await asyncio.gather(as_request(committed, create), as_request(committed, delete_account(person)), return_exceptions=True)

            ownerless = await committed.session.fetchval(
                "SELECT count(*) FROM fellowship.fellowship f WHERE f.name = $1 AND f.is_deleted = false AND NOT EXISTS"
                " (SELECT 1 FROM fellowship.membership m WHERE m.fellowship_id = f.id AND m.role = 'owner' AND m.is_deleted = false)",
                name,
            )
            assert ownerless == 0, outcomes
            # Exactly one side wins: the deletion is refused because they now own it, or the creation fails because they are gone.
            assert outcomes[1] in ("deleted", AccountErrorCode.OWNS_FELLOWSHIPS.value), outcomes
            assert await count(committed, "fellowship.fellowship WHERE name = $1", name) == (0 if outcomes[1] == "deleted" else 1)
    finally:
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE name = ANY($1::text[]) RETURNING id", created_names)
