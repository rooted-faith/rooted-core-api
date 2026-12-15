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
from portal.application.fellowship.fellowship_service import FellowshipService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, MembershipEndReason
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings, StubPrimaryStore
from tests.infrastructure.persistence.db import (
    open_session_or_skip,
    skip_unless_application_dismissal,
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


def reject(manager: EndUser, fellowship_id: UUID, application_id: UUID):
    async def call(service):
        return (await service.reject_application(auth_user_id=manager.auth_user_id, fellowship_id=fellowship_id, application_id=application_id)).status.value

    return call


def withdraw(applicant: EndUser, application_id: UUID):
    async def call(service):
        return (await service.withdraw_application(auth_user_id=applicant.auth_user_id, application_id=application_id)).status.value

    return call


def dismiss(applicant: EndUser, application_id: UUID):
    async def call(service):
        return (await service.dismiss_application_result(auth_user_id=applicant.auth_user_id, application_id=application_id)).status.value

    return call


def my_applications(applicant: EndUser):
    async def call(service):
        return [(item.id, item.status.value) for item in (await service.list_my_applications(auth_user_id=applicant.auth_user_id)).items]

    return call


async def is_listed_member(committed: Committed, person: EndUser) -> bool:
    """Whether `GET /fellowships` lists the Fellowship for this person, read on its own connection."""
    session = await open_session_or_skip()
    service = FellowshipService(
        end_user_repository=EndUsers(committed.end_users),
        fellowship_repository=FellowshipRepository(session),
        capacity_settings=StubCapacitySettings(max_active_members=50),
        primary_fellowship_store=StubPrimaryStore(),
    )
    try:
        return committed.fellowship_id in [item.id for item in (await service.list_fellowships(auth_user_id=person.auth_user_id)).items]
    finally:
        await session.close()


async def decision_target(committed: Committed, person: EndUser):
    """What a tapped decision push resolves to: applications are read first, and a membership wins."""
    applications = await as_request(committed, 50, my_applications(person))
    if await is_listed_member(committed, person):
        return "member"
    return applications[0] if applications else None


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


async def wait_until_blocked_on_a_lock(session: Session, *, waiting: int = 1) -> None:
    for _ in range(200):
        blocked = await session.fetchval("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query ILIKE '%fellowship.fellowship%'")
        if blocked >= waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"fewer than {waiting} requests waited on the Fellowship lock")


async def in_lock_order(committed: Committed, first, second) -> tuple:
    """Queue both requests on the held Fellowship lock, so `second` started before `first` committed."""
    holder = await open_session_or_skip()
    try:
        await FellowshipRepository(holder).lock_fellowship(committed.fellowship_id)
        leading = asyncio.create_task(as_request(committed, 50, first))
        await wait_until_blocked_on_a_lock(committed.session)
        following = asyncio.create_task(as_request(committed, 50, second))
        await wait_until_blocked_on_a_lock(committed.session, waiting=2)
        await holder.rollback()
        return await leading, await following
    finally:
        await holder.close()


async def pending_applicant(committed: Committed) -> tuple[EndUser, EndUser, UUID]:
    owner = await committed.fellowship_with_owner()
    applicant = await committed.end_user()
    await as_request(committed, 50, join(applicant, await issue(committed, owner, "approval")))
    application_id = await committed.session.fetchval("SELECT id FROM fellowship.application WHERE fellowship_id = $1", committed.fellowship_id)
    return owner, applicant, application_id


async def rejected_applicant(committed: Committed) -> tuple[EndUser, EndUser, UUID]:
    await skip_unless_application_dismissal(committed.session)
    owner, applicant, application_id = await pending_applicant(committed)
    assert await as_request(committed, 50, reject(owner, committed.fellowship_id, application_id)) == "rejected"
    return owner, applicant, application_id


async def reapply(committed: Committed, owner: EndUser, applicant: EndUser) -> UUID:
    assert await as_request(committed, 50, join(applicant, await issue(committed, owner, "approval"))) == "pending_approval"
    return await committed.session.fetchval(
        "SELECT id FROM fellowship.application WHERE fellowship_id = $1 AND user_id = $2 AND status = 'pending'", committed.fellowship_id, applicant.id
    )


async def dismissed_at(committed: Committed, application_id: UUID) -> str | None:
    # As text, because fetchval drops the fraction of a second from a timestamp.
    return await committed.session.fetchval("SELECT applicant_dismissed_at::text FROM fellowship.application WHERE id = $1", application_id)


async def stored_status(committed: Committed, application_id: UUID) -> str:
    return await committed.session.fetchval("SELECT status FROM fellowship.application WHERE id = $1", application_id)


@pytest.mark.asyncio
async def test_approval_waiting_behind_a_withdrawal_admits_nobody(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)

    outcomes = await in_lock_order(committed, withdraw(applicant, application_id), approve(owner, committed.fellowship_id, application_id))

    assert outcomes == ("cancelled", FellowshipErrorCode.APPLICATION_NOT_PENDING.value)
    assert await stored_status(committed, application_id) == "cancelled"
    assert await active_member_count(committed) == 1
    assert await committed.session.fetchval("SELECT usage_count FROM fellowship.invitation WHERE fellowship_id = $1", committed.fellowship_id) == 0


@pytest.mark.asyncio
async def test_withdrawal_waiting_behind_an_approval_reports_the_membership(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)

    outcomes = await in_lock_order(committed, approve(owner, committed.fellowship_id, application_id), withdraw(applicant, application_id))

    assert outcomes == ("approved", FellowshipErrorCode.ALREADY_MEMBER.value)
    assert await stored_status(committed, application_id) == "approved"
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_withdrawal_and_rejection_settle_on_whichever_came_first(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)

    outcomes = await in_lock_order(committed, reject(owner, committed.fellowship_id, application_id), withdraw(applicant, application_id))
    assert outcomes == ("rejected", FellowshipErrorCode.APPLICATION_NOT_PENDING.value)
    assert await stored_status(committed, application_id) == "rejected"

    await as_request(committed, 50, join(applicant, await issue(committed, owner, "approval")))
    reapplied_id = await committed.session.fetchval(
        "SELECT id FROM fellowship.application WHERE fellowship_id = $1 AND status = 'pending'", committed.fellowship_id
    )
    outcomes = await in_lock_order(committed, withdraw(applicant, reapplied_id), reject(owner, committed.fellowship_id, reapplied_id))
    assert outcomes == ("cancelled", FellowshipErrorCode.APPLICATION_NOT_PENDING.value)
    assert await stored_status(committed, reapplied_id) == "cancelled"


@pytest.mark.asyncio
async def test_concurrent_withdrawals_both_report_the_first_one(committed) -> None:
    _, applicant, application_id = await pending_applicant(committed)

    async def withdrawn_at(service):
        return (await service.withdraw_application(auth_user_id=applicant.auth_user_id, application_id=application_id)).decided_at

    first, second = await in_lock_order(committed, withdrawn_at, withdrawn_at)

    assert first is not None
    assert first == second


@pytest.mark.asyncio
async def test_withdrawal_waiting_behind_a_direct_admission_reports_the_membership(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)
    direct = await issue(committed, owner, "direct")

    outcomes = await in_lock_order(committed, join(applicant, direct), withdraw(applicant, application_id))

    assert outcomes == ("admitted", FellowshipErrorCode.ALREADY_MEMBER.value)
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_withdrawn_applicant_reapplies_and_is_admitted_once(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)
    assert await as_request(committed, 50, withdraw(applicant, application_id)) == "cancelled"

    assert await as_request(committed, 50, join(applicant, await issue(committed, owner, "approval"))) == "pending_approval"
    reapplied_id = await committed.session.fetchval(
        "SELECT id FROM fellowship.application WHERE fellowship_id = $1 AND status = 'pending'", committed.fellowship_id
    )

    assert await as_request(committed, 50, approve(owner, committed.fellowship_id, application_id)) == FellowshipErrorCode.APPLICATION_NOT_PENDING.value
    assert await as_request(committed, 50, approve(owner, committed.fellowship_id, reapplied_id)) == "approved"
    assert await active_member_count(committed) == 2


@pytest.mark.asyncio
async def test_dismissal_persists_across_sessions_and_keeps_the_manager_record(committed) -> None:
    owner, applicant, application_id = await rejected_applicant(committed)
    assert await as_request(committed, 50, my_applications(applicant)) == [(application_id, "rejected")]
    assert await as_request(committed, 50, my_applications(applicant)) == [(application_id, "rejected")]

    assert await as_request(committed, 50, dismiss(applicant, application_id)) == "rejected"
    assert await as_request(committed, 50, dismiss(applicant, application_id)) == "rejected"

    assert await as_request(committed, 50, my_applications(applicant)) == []

    async def reviewed(service):
        result = await service.list_applications(auth_user_id=owner.auth_user_id, fellowship_id=committed.fellowship_id, status="rejected")
        return [item.id for item in result.items]

    assert await as_request(committed, 50, reviewed) == [application_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("dismissed_first", [True, False], ids=["dismissed", "still-shown"])
async def test_an_older_rejection_never_returns_once_a_newer_attempt_settles(committed, dismissed_first: bool) -> None:
    owner, applicant, old_id = await rejected_applicant(committed)
    if dismissed_first:
        await as_request(committed, 50, dismiss(applicant, old_id))

    withdrawn_id = await reapply(committed, owner, applicant)
    assert await as_request(committed, 50, my_applications(applicant)) == [(withdrawn_id, "pending")]
    await as_request(committed, 50, withdraw(applicant, withdrawn_id))
    assert await as_request(committed, 50, my_applications(applicant)) == []

    rejected_id = await reapply(committed, owner, applicant)
    await as_request(committed, 50, reject(owner, committed.fellowship_id, rejected_id))
    assert await as_request(committed, 50, my_applications(applicant)) == [(rejected_id, "rejected")]
    await as_request(committed, 50, dismiss(applicant, rejected_id))
    assert await as_request(committed, 50, my_applications(applicant)) == []

    approved_id = await reapply(committed, owner, applicant)
    await as_request(committed, 50, approve(owner, committed.fellowship_id, approved_id))
    assert await as_request(committed, 50, my_applications(applicant)) == []


@pytest.mark.asyncio
async def test_a_stale_dismissal_hides_neither_a_new_attempt_nor_its_decision(committed) -> None:
    owner, applicant, old_id = await rejected_applicant(committed)
    new_id = await reapply(committed, owner, applicant)

    assert await as_request(committed, 50, dismiss(applicant, old_id)) == "rejected"
    assert await as_request(committed, 50, my_applications(applicant)) == [(new_id, "pending")]

    await as_request(committed, 50, reject(owner, committed.fellowship_id, new_id))
    assert await as_request(committed, 50, dismiss(applicant, old_id)) == "rejected"
    assert await as_request(committed, 50, my_applications(applicant)) == [(new_id, "rejected")]


@pytest.mark.asyncio
async def test_concurrent_dismissals_both_succeed_and_store_one_time(committed) -> None:
    _, applicant, application_id = await rejected_applicant(committed)

    outcomes = await asyncio.gather(*(as_request(committed, 50, dismiss(applicant, application_id)) for _ in range(5)))
    stored = await dismissed_at(committed, application_id)
    await as_request(committed, 50, dismiss(applicant, application_id))

    assert outcomes == ["rejected"] * 5
    assert stored is not None
    assert await dismissed_at(committed, application_id) == stored


@pytest.mark.asyncio
async def test_dismissal_before_the_decision_is_refused_and_the_rejection_stays_visible(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)
    await skip_unless_application_dismissal(committed.session)

    assert await as_request(committed, 50, dismiss(applicant, application_id)) == FellowshipErrorCode.APPLICATION_NOT_REJECTED.value
    await as_request(committed, 50, reject(owner, committed.fellowship_id, application_id))

    assert await as_request(committed, 50, my_applications(applicant)) == [(application_id, "rejected")]


@pytest.mark.asyncio
async def test_dismissal_after_the_fellowship_was_dissolved_still_succeeds(committed) -> None:
    _, applicant, application_id = await rejected_applicant(committed)
    await FellowshipRepository(committed.session).dissolve_fellowship(committed.fellowship_id)
    await committed.session.commit()

    assert await as_request(committed, 50, my_applications(applicant)) == []
    assert await as_request(committed, 50, dismiss(applicant, application_id)) == "rejected"


@pytest.mark.asyncio
async def test_another_persons_dismissal_changes_nothing(committed) -> None:
    owner, applicant, application_id = await rejected_applicant(committed)

    for other in (await committed.end_user(), owner):
        assert await as_request(committed, 50, dismiss(other, application_id)) == FellowshipErrorCode.APPLICATION_NOT_FOUND.value
    assert await dismissed_at(committed, application_id) is None
    assert await as_request(committed, 50, my_applications(applicant)) == [(application_id, "rejected")]


@pytest.mark.asyncio
async def test_another_persons_withdrawal_changes_nothing(committed) -> None:
    owner, _, application_id = await pending_applicant(committed)
    stranger = await committed.end_user()

    assert await as_request(committed, 50, withdraw(stranger, application_id)) == FellowshipErrorCode.APPLICATION_NOT_FOUND.value
    assert await as_request(committed, 50, withdraw(owner, application_id)) == FellowshipErrorCode.APPLICATION_NOT_FOUND.value
    assert await stored_status(committed, application_id) == "pending"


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


@pytest.mark.asyncio
async def test_a_decision_push_resolves_to_the_stored_state_through_the_whole_lifecycle(committed) -> None:
    owner, applicant, rejected_id = await rejected_applicant(committed)
    stranger = await committed.end_user()
    assert await decision_target(committed, applicant) == (rejected_id, "rejected")
    assert await decision_target(committed, stranger) is None

    await as_request(committed, 50, dismiss(applicant, rejected_id))
    assert await decision_target(committed, applicant) is None

    withdrawn_id = await reapply(committed, owner, applicant)
    assert await decision_target(committed, applicant) == (withdrawn_id, "pending")
    await as_request(committed, 50, withdraw(applicant, withdrawn_id))
    assert await decision_target(committed, applicant) is None

    approved_id = await reapply(committed, owner, applicant)
    await as_request(committed, 50, approve(owner, committed.fellowship_id, approved_id))
    assert await decision_target(committed, applicant) == "member"

    membership = await FellowshipRepository(committed.session).get_membership(fellowship_id=committed.fellowship_id, user_id=applicant.id)
    await FellowshipRepository(committed.session).end_membership(membership_id=membership.id, reason=MembershipEndReason.LEFT)
    await committed.session.commit()
    assert await decision_target(committed, applicant) is None

    again_id = await reapply(committed, owner, applicant)
    assert await decision_target(committed, applicant) == (again_id, "pending")
    await FellowshipRepository(committed.session).dissolve_fellowship(committed.fellowship_id)
    await committed.session.commit()
    assert await decision_target(committed, applicant) is None
    assert await decision_target(committed, owner) is None


@pytest.mark.asyncio
async def test_an_approval_between_the_two_reads_is_never_lost_when_applications_are_read_first(committed) -> None:
    owner, applicant, application_id = await pending_applicant(committed)
    await skip_unless_application_dismissal(committed.session)

    assert await as_request(committed, 50, my_applications(applicant)) == [(application_id, "pending")]
    assert await as_request(committed, 50, approve(owner, committed.fellowship_id, application_id)) == "approved"

    assert await is_listed_member(committed, applicant)
