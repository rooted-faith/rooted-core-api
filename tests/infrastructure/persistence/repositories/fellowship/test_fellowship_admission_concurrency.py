"""Admission invariants under real PostgreSQL concurrency: two requests race on separate connections.

Each simulated request runs the real FellowshipAdmissionService on its own Session and commits afterwards,
as CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

from portal.application.fellowship.commands import JoinByInvitationCommand
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import (
    open_session_or_skip,
    skip_unless_fellowship_description,
    skip_unless_invitation_management_revision,
    skip_unless_invitation_name,
)


class EndUsers:
    def __init__(self, end_users: list[EndUser]):
        self.by_auth = {end_user.auth_user_id: end_user for end_user in end_users}

    async def get_by_auth_user_id(self, auth_user_id: UUID):
        return self.by_auth.get(auth_user_id)


class Committed:
    """Rows committed for one test, removed afterwards."""

    def __init__(self, session: Session):
        self.session = session
        self.end_users: list[EndUser] = []
        self.fellowship_id: UUID | None = None

    async def end_user(self) -> EndUser:
        auth_user_id = await self.session.fetchval(
            "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
        )
        end_user_id = await self.session.fetchval(
            "INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id
        )
        end_user = EndUser(id=end_user_id, auth_user_id=auth_user_id)
        self.end_users.append(end_user)
        return end_user

    async def fellowship_with_owner(self) -> EndUser:
        owner = await self.end_user()
        self.fellowship_id = await self.session.fetchval(
            "INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Race', 'test', 'test') RETURNING id"
        )
        await self.session.fetchval(
            "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by)"
            " VALUES ($1, $2, 'owner', now(), 'test', 'test') RETURNING id",
            self.fellowship_id,
            owner.id,
        )
        return owner

    async def cleanup(self) -> None:
        if self.fellowship_id is not None:
            await self.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", self.fellowship_id)
        for end_user in self.end_users:
            await self.session.fetchval("DELETE FROM app.\"user\" WHERE id = $1 RETURNING id", end_user.id)
            await self.session.fetchval("DELETE FROM auth.\"user\" WHERE id = $1 RETURNING id", end_user.auth_user_id)


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    missing = await session.fetchval("SELECT to_regclass('fellowship.application') IS NULL OR to_regclass('fellowship.reentry_restriction') IS NULL")
    if missing:
        await session.close()
        pytest.skip("ROO-125 tables are not migrated yet (docs/migrations/roo-125-fellowship-invitations-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    await skip_unless_invitation_name(session, close_on_skip=True)
    await skip_unless_invitation_management_revision(session, close_on_skip=True)
    rows = Committed(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


async def as_request(committed: Committed, max_active_members: int, call):
    """Run one request on its own connection; return the result or the API error code."""
    session = await open_session_or_skip()
    service = FellowshipAdmissionService(
        end_user_repository=EndUsers(committed.end_users),
        fellowship_repository=FellowshipRepository(session),
        admission_repository=FellowshipAdmissionRepository(session),
        capacity_settings=StubCapacitySettings(max_active_members=max_active_members),
    )
    try:
        try:
            outcome = await call(service)
        except ApiBaseException as error:
            outcome = error.error_code
        await session.commit()
        return outcome
    finally:
        await session.close()


async def issue(committed: Committed, owner: EndUser, policy: str, *, validity: str = "7d") -> str:
    from portal.application.fellowship.commands import IssueInvitationCommand

    async def call(service):
        return await service.issue_invitation(
            auth_user_id=owner.auth_user_id, command=IssueInvitationCommand(fellowship_id=committed.fellowship_id, admission_policy=policy, validity=validity)
        )

    return (await as_request(committed, 50, call)).token


def issue_permanent(owner: EndUser, fellowship_id: UUID, policy: str):
    from portal.application.fellowship.commands import IssueInvitationCommand

    async def call(service):
        return await service.issue_invitation(
            auth_user_id=owner.auth_user_id, command=IssueInvitationCommand(fellowship_id=fellowship_id, admission_policy=policy, validity="permanent")
        )

    return call


def join(end_user: EndUser, token: str):
    async def call(service):
        return (
            await service.join_by_invitation(auth_user_id=end_user.auth_user_id, command=JoinByInvitationCommand(token=token, covenant_accepted=True))
        ).outcome.value

    return call


def approve(manager: EndUser, fellowship_id: UUID, application_id: UUID):
    async def call(service):
        return (await service.approve_application(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, application_id=application_id)).status.value

    return call


async def active_member_count(committed: Committed) -> int:
    return await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.membership WHERE fellowship_id = $1 AND is_deleted = false", committed.fellowship_id
    )


@pytest.mark.asyncio
async def test_concurrent_direct_joins_cannot_overfill_the_final_place(committed) -> None:
    owner = await committed.fellowship_with_owner()
    first, second = await committed.end_user(), await committed.end_user()
    token = await issue(committed, owner, "direct")

    outcomes = await asyncio.gather(as_request(committed, 2, join(first, token)), as_request(committed, 2, join(second, token)))

    assert sorted(outcomes) == sorted(["admitted", FellowshipErrorCode.FULL.value])
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_concurrent_joins_by_the_same_person_create_one_membership(committed) -> None:
    owner = await committed.fellowship_with_owner()
    invitee = await committed.end_user()
    token = await issue(committed, owner, "direct")

    outcomes = await asyncio.gather(as_request(committed, 50, join(invitee, token)), as_request(committed, 50, join(invitee, token)))

    assert sorted(outcomes) == sorted(["admitted", FellowshipErrorCode.ALREADY_MEMBER.value])
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_concurrent_applications_by_the_same_person_queue_one(committed) -> None:
    owner = await committed.fellowship_with_owner()
    invitee = await committed.end_user()
    token = await issue(committed, owner, "approval")

    outcomes = await asyncio.gather(as_request(committed, 50, join(invitee, token)), as_request(committed, 50, join(invitee, token)))

    assert sorted(outcomes) == sorted(["pending_approval", FellowshipErrorCode.APPLICATION_PENDING.value])
    pending = await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.application WHERE fellowship_id = $1 AND status = 'pending'", committed.fellowship_id
    )
    assert pending == 1


@pytest.mark.asyncio
async def test_concurrent_approvals_cannot_overfill_the_final_place(committed) -> None:
    owner = await committed.fellowship_with_owner()
    first, second = await committed.end_user(), await committed.end_user()
    token = await issue(committed, owner, "approval")
    await as_request(committed, 2, join(first, token))
    await as_request(committed, 2, join(second, token))
    application_ids = await committed.session.fetchvals(
        "SELECT id FROM fellowship.application WHERE fellowship_id = $1 ORDER BY created_at", committed.fellowship_id
    )

    outcomes = await asyncio.gather(*(as_request(committed, 2, approve(owner, committed.fellowship_id, application_id)) for application_id in application_ids))

    assert sorted(outcomes) == sorted(["approved", FellowshipErrorCode.FULL.value])
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_concurrent_approvals_of_one_application_admit_once(committed) -> None:
    owner = await committed.fellowship_with_owner()
    invitee = await committed.end_user()
    token = await issue(committed, owner, "approval")
    await as_request(committed, 50, join(invitee, token))
    application_id = await committed.session.fetchval("SELECT id FROM fellowship.application WHERE fellowship_id = $1", committed.fellowship_id)

    outcomes = await asyncio.gather(
        as_request(committed, 50, approve(owner, committed.fellowship_id, application_id)),
        as_request(committed, 50, approve(owner, committed.fellowship_id, application_id)),
    )

    assert sorted(outcomes) == sorted(["approved", FellowshipErrorCode.APPLICATION_NOT_PENDING.value])
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_active_reentry_restriction_blocks_join_until_lifted(committed) -> None:
    owner = await committed.fellowship_with_owner()
    removed = await committed.end_user()
    token = await issue(committed, owner, "direct")
    restriction_id = await committed.session.fetchval(
        "INSERT INTO fellowship.reentry_restriction (fellowship_id, user_id, restricted_by_user_id, created_by, updated_by)"
        " VALUES ($1, $2, $3, 'test', 'test') RETURNING id",
        committed.fellowship_id,
        removed.id,
        owner.id,
    )

    assert await as_request(committed, 50, join(removed, token)) == FellowshipErrorCode.REENTRY_RESTRICTED.value
    await committed.session.fetchval("UPDATE fellowship.reentry_restriction SET lifted_at = now() WHERE id = $1 RETURNING id", restriction_id)
    assert await as_request(committed, 50, join(removed, token)) == "admitted"


async def wait_until_blocked_on_a_lock(session: Session) -> None:
    for _ in range(200):
        if await session.fetchval("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query ILIKE '%fellowship.fellowship%'"):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("join never waited on the Fellowship lock")


@pytest.mark.asyncio
async def test_join_waiting_on_the_lock_sees_a_revocation_committed_meanwhile(committed) -> None:
    owner = await committed.fellowship_with_owner()
    invitee = await committed.end_user()
    token = await issue(committed, owner, "direct")
    invitation_id = await committed.session.fetchval("SELECT id FROM fellowship.invitation WHERE token = $1", token)

    holder = await open_session_or_skip()
    try:
        await FellowshipRepository(holder).lock_fellowship(committed.fellowship_id)
        joining = asyncio.create_task(as_request(committed, 50, join(invitee, token)))
        await wait_until_blocked_on_a_lock(committed.session)

        async def revoke(service):
            return await service.revoke_invitation(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, invitation_id=invitation_id)

        revoking = asyncio.create_task(as_request(committed, 50, revoke))
        await asyncio.sleep(0.1)
        await holder.rollback()
        outcome = await joining
        await revoking
    finally:
        await holder.close()

    assert outcome == FellowshipErrorCode.INVITATION_REVOKED.value
    assert await active_member_count(committed) == 1


@pytest.mark.asyncio
async def test_concurrent_permanent_creates_for_same_policy_admit_one(committed) -> None:
    owner = await committed.fellowship_with_owner()

    outcomes = await asyncio.gather(
        as_request(committed, 50, issue_permanent(owner, committed.fellowship_id, "approval")),
        as_request(committed, 50, issue_permanent(owner, committed.fellowship_id, "approval")),
    )

    successes = [item for item in outcomes if not isinstance(item, str)]
    errors = [item for item in outcomes if isinstance(item, str)]
    assert len(successes) == 1
    assert errors == [FellowshipErrorCode.PERMANENT_INVITATION_EXISTS.value]
    count = await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.invitation"
        " WHERE fellowship_id = $1 AND admission_policy = 'approval' AND validity = 'permanent' AND revoked_at IS NULL",
        committed.fellowship_id,
    )
    assert count == 1


@pytest.mark.asyncio
async def test_concurrent_permanent_creates_for_different_policies_both_succeed(committed) -> None:
    owner = await committed.fellowship_with_owner()

    outcomes = await asyncio.gather(
        as_request(committed, 50, issue_permanent(owner, committed.fellowship_id, "approval")),
        as_request(committed, 50, issue_permanent(owner, committed.fellowship_id, "direct")),
    )

    assert all(not isinstance(item, str) for item in outcomes)
    policies = await committed.session.fetchvals(
        "SELECT admission_policy FROM fellowship.invitation"
        " WHERE fellowship_id = $1 AND validity = 'permanent' AND revoked_at IS NULL ORDER BY admission_policy",
        committed.fellowship_id,
    )
    assert policies == ["approval", "direct"]


@pytest.mark.asyncio
async def test_direct_admission_increments_usage_once_under_retry(committed) -> None:
    owner = await committed.fellowship_with_owner()
    invitee = await committed.end_user()
    token = await issue(committed, owner, "direct", validity="permanent")
    invitation_id = await committed.session.fetchval("SELECT id FROM fellowship.invitation WHERE token = $1", token)

    outcomes = await asyncio.gather(as_request(committed, 50, join(invitee, token)), as_request(committed, 50, join(invitee, token)))

    assert sorted(outcomes) == sorted(["admitted", FellowshipErrorCode.ALREADY_MEMBER.value])
    assert await committed.session.fetchval("SELECT usage_count FROM fellowship.invitation WHERE id = $1", invitation_id) == 1
