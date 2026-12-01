"""Notification preferences on real PostgreSQL: one row per membership, retries, races, and departure (ROO-143).

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID

import pytest
import pytest_asyncio

from portal.application.fellowship.commands import UpdateNotificationPreferencesCommand
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_notification_preference_service import FellowshipNotificationPreferenceService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.persistence.repositories.app.end_user_repository import PreferencesRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_notification_preference_repository import FellowshipNotificationPreferenceRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    if await session.fetchval("SELECT to_regclass('fellowship.notification_preference') IS NULL"):
        await session.close()
        pytest.skip("ROO-143 table is not migrated yet (docs/migrations/roo-143-fellowship-notification-preferences-checklist.md)")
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
    services = SimpleNamespace(
        preferences=FellowshipNotificationPreferenceService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            preference_repository=FellowshipNotificationPreferenceRepository(session),
        ),
        departures=FellowshipDepartureService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            admission_repository=FellowshipAdmissionRepository(session),
            primary_fellowship_store=PrimaryFellowshipStore(PreferencesRepository(session)),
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


def update(member: EndUser, fellowship_id: UUID, **changes):
    async def call(services):
        command = UpdateNotificationPreferencesCommand(fellowship_id=fellowship_id, **changes)
        return await services.preferences.update_preferences(auth_user_id=member.auth_user_id, command=command)

    return call


def read(member: EndUser, fellowship_id: UUID):
    async def call(services):
        return await services.preferences.get_preferences(auth_user_id=member.auth_user_id, fellowship_id=fellowship_id)

    return call


async def rows_for(committed: Committed, member: EndUser) -> int:
    return await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.notification_preference p JOIN fellowship.membership m ON m.id = p.membership_id"
        " WHERE m.user_id = $1 AND p.is_deleted = false",
        member.id,
    )


def switches(result) -> dict[str, bool]:
    return {item.category: item.enabled for item in result.categories}


@pytest.mark.asyncio
async def test_switches_round_trip_and_a_second_change_updates_the_same_row(committed: Committed) -> None:
    await committed.fellowship_with_owner()
    member = await add_member(committed)

    await as_request(committed, update(member, committed.fellowship_id, categories={"comments": False}))
    await as_request(committed, update(member, committed.fellowship_id, paused=True))
    result = await as_request(committed, read(member, committed.fellowship_id))

    assert result.paused is True
    assert switches(result) == {"announcements": True, "schedule_changes": True, "comments": False, "prayers": True, "group_and_role_changes": True}
    assert await rows_for(committed, member) == 1


@pytest.mark.asyncio
async def test_concurrent_first_changes_leave_one_row_with_both_applied(committed: Committed) -> None:
    await committed.fellowship_with_owner()
    member = await add_member(committed)

    outcomes = await asyncio.gather(
        as_request(committed, update(member, committed.fellowship_id, categories={"comments": False})),
        as_request(committed, update(member, committed.fellowship_id, categories={"prayers": False})),
    )

    assert not any(isinstance(outcome, str) for outcome in outcomes)
    result = await as_request(committed, read(member, committed.fellowship_id))
    assert (switches(result)["comments"], switches(result)["prayers"]) == (False, False)
    assert await rows_for(committed, member) == 1


@pytest.mark.asyncio
async def test_departure_takes_preferences_out_of_view(committed: Committed) -> None:
    await committed.fellowship_with_owner()
    member = await add_member(committed)
    await as_request(committed, update(member, committed.fellowship_id, paused=True))

    async def leave(services):
        await services.departures.leave_fellowship(auth_user_id=member.auth_user_id, fellowship_id=committed.fellowship_id)

    await as_request(committed, leave)

    assert await as_request(committed, read(member, committed.fellowship_id)) == FellowshipErrorCode.NOT_MEMBER.value
    repository_view = FellowshipNotificationPreferenceRepository(committed.session)
    ended_membership = await committed.session.fetchval(
        "SELECT id FROM fellowship.membership WHERE user_id = $1 AND fellowship_id = $2", member.id, committed.fellowship_id
    )
    assert await repository_view.get_preference(ended_membership) is None


@pytest.mark.asyncio
async def test_listing_a_fellowships_preferences_returns_current_memberships_only(committed: Committed) -> None:
    """Push delivery (ROO-150) reads every stored row at once; a departed member's row is gone, an untouched member has none."""
    await committed.fellowship_with_owner()
    quiet, departed = await add_member(committed), await add_member(committed)
    await add_member(committed)  # never changes anything: no row
    await as_request(committed, update(quiet, committed.fellowship_id, paused=True))
    await as_request(committed, update(departed, committed.fellowship_id, categories={"comments": False}))

    async def leave(services):
        await services.departures.leave_fellowship(auth_user_id=departed.auth_user_id, fellowship_id=committed.fellowship_id)

    await as_request(committed, leave)

    rows = await FellowshipNotificationPreferenceRepository(committed.session).list_preferences(committed.fellowship_id)
    quiet_membership = await committed.session.fetchval(
        "SELECT id FROM fellowship.membership WHERE user_id = $1 AND fellowship_id = $2 AND is_deleted = false", quiet.id, committed.fellowship_id
    )
    assert [(row.membership_id, row.paused) for row in rows] == [(quiet_membership, True)]
