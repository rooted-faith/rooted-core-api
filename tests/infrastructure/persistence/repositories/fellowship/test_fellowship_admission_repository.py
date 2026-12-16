"""FellowshipAdmissionRepository reads and writes against real PostgreSQL (rolled back after each test)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from asyncpg import CheckViolationError

from portal.application.fellowship.commands import IssueInvitationCommand, JoinByInvitationCommand
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import skip_unless_application_dismissal
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import EndUsers

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


async def _skip_unless_application_table(session: Session) -> None:
    if await session.fetchval("SELECT to_regclass('fellowship.application') IS NULL"):
        pytest.skip("ROO-125 tables are not migrated yet (docs/migrations/roo-125-fellowship-invitations-checklist.md)")


async def _end_user(session: Session, display_name: str) -> EndUser:
    auth_user_id = await session.fetchval(
        "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
    )
    end_user_id = await session.fetchval(
        "INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id
    )
    await session.execute(
        "INSERT INTO app.user_preferences (user_id, display_name, created_by, updated_by) VALUES ($1, $2, 'test', 'test')", end_user_id, display_name
    )
    return EndUser(id=end_user_id, auth_user_id=auth_user_id)


async def _fellowship(session: Session, owner: EndUser) -> UUID:
    fellowship_id = await session.fetchval("INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Northside', 'test', 'test') RETURNING id")
    await session.execute(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by) VALUES ($1, $2, 'owner', now(), 'test', 'test')",
        fellowship_id,
        owner.id,
    )
    return fellowship_id


@pytest.mark.asyncio
async def test_invitation_and_application_round_trip_through_real_tables(db_session) -> None:
    await _skip_unless_application_table(db_session)
    from tests.infrastructure.persistence.db import skip_unless_fellowship_description, skip_unless_invitation_management_revision, skip_unless_invitation_name

    await skip_unless_fellowship_description(db_session)
    await skip_unless_invitation_name(db_session)
    await skip_unless_invitation_management_revision(db_session)
    owner = await _end_user(db_session, "Owner")
    invitee = await _end_user(db_session, "Grace")
    fellowship_id = await _fellowship(db_session, owner)
    clock = {"now": START}
    service = FellowshipAdmissionService(
        end_user_repository=EndUsers([owner, invitee]),
        fellowship_repository=FellowshipRepository(db_session),
        admission_repository=FellowshipAdmissionRepository(db_session),
        capacity_settings=StubCapacitySettings(),
        clock=lambda: clock["now"],
    )

    direct = await service.issue_invitation(
        auth_user_id=owner.auth_user_id, command=IssueInvitationCommand(fellowship_id=fellowship_id, admission_policy="direct", name="Direct link")
    )
    clock["now"] = START + timedelta(minutes=1)
    approval = await service.issue_invitation(
        auth_user_id=owner.auth_user_id,
        command=IssueInvitationCommand(fellowship_id=fellowship_id, admission_policy="approval", validity="permanent", name=" Sunday newcomers "),
    )
    listed = await service.list_invitations(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id)
    assert [(item.id, item.name, item.admission_policy.value, item.expires_at, item.usage_count) for item in listed.items] == [
        (approval.id, "Sunday newcomers", "approval", None, 0),
        (direct.id, "Direct link", "direct", START + timedelta(days=7), 0),
    ]
    assert approval.creator.user_id == owner.id
    assert approval.creator.display_name == "Owner"

    pending = await service.join_by_invitation(auth_user_id=invitee.auth_user_id, command=JoinByInvitationCommand(token=approval.token, covenant_accepted=True))
    assert pending.application.display_name == "Grace"
    queued = await service.list_applications(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id, status="pending")
    assert [(item.id, item.display_name) for item in queued.items] == [(pending.application.id, "Grace")]

    revoked = await service.revoke_invitation(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id, invitation_id=approval.id)
    assert (revoked.name, revoked.status.value, revoked.usage_count) == ("Sunday newcomers", "revoked", 0)
    assert [item.id for item in (await service.list_invitations(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id)).items] == [direct.id]
    with pytest.raises(ApiBaseException) as raised:
        await service.resolve_invitation(auth_user_id=invitee.auth_user_id, token=approval.token)
    assert raised.value.error_code == FellowshipErrorCode.INVITATION_REVOKED.value

    approved = await service.approve_application(auth_user_id=owner.auth_user_id, fellowship_id=fellowship_id, application_id=pending.application.id)
    assert (approved.status.value, approved.decided_at) == ("approved", START + timedelta(minutes=1))
    membership = await FellowshipRepository(db_session).get_membership(fellowship_id=fellowship_id, user_id=invitee.id)
    assert (membership.role.value, membership.covenant_accepted_at) == ("member", START + timedelta(minutes=1))
    assert await db_session.fetchval("SELECT usage_count FROM fellowship.invitation WHERE id = $1", approval.id) == 1


async def _apply(session: Session, fellowship_id: UUID, applicant: EndUser, status: str, created_at: datetime, decided_at: datetime | None = None) -> UUID:
    return await session.fetchval(
        "INSERT INTO fellowship.application (fellowship_id, user_id, status, covenant_accepted_at, created_at, decided_at, created_by, updated_by)"
        " VALUES ($1, $2, $3, $4, $4, $5, 'test', 'test') RETURNING id",
        fellowship_id,
        applicant.id,
        status,
        created_at,
        decided_at,
    )


async def _membership(session: Session, fellowship_id: UUID, member: EndUser, *, created_at: datetime, ended: bool) -> None:
    await session.fetchval(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_at, is_deleted, created_by, updated_by)"
        " VALUES ($1, $2, 'member', $3, $3, $4, 'test', 'test') RETURNING id",
        fellowship_id,
        member.id,
        created_at,
        ended,
    )


@pytest_asyncio.fixture
async def applicant_world(db_session):
    await _skip_unless_application_table(db_session)
    await skip_unless_application_dismissal(db_session)
    owner = await _end_user(db_session, "Owner")
    applicant = await _end_user(db_session, "Grace")
    return db_session, owner, applicant


async def _latest(session: Session, applicant: EndUser) -> list[tuple[UUID, str]]:
    return [(item.id, item.status.value) for item in await FellowshipAdmissionRepository(session).list_latest_applications_of_user(applicant.id)]


@pytest.mark.asyncio
async def test_latest_application_is_one_per_fellowship_and_only_the_callers(applicant_world) -> None:
    session, owner, applicant = applicant_world
    other = await _end_user(session, "Other")
    first, second = await _fellowship(session, owner), await _fellowship(session, owner)
    await _apply(session, first, applicant, "rejected", START, START + timedelta(hours=1))
    reapplied = await _apply(session, first, applicant, "pending", START + timedelta(days=1))
    rejected = await _apply(session, second, applicant, "rejected", START, START + timedelta(hours=1))
    await _apply(session, first, other, "pending", START + timedelta(days=2))

    items = await FellowshipAdmissionRepository(session).list_latest_applications_of_user(applicant.id)

    assert {(item.id, item.fellowship_id, item.fellowship_name, item.status.value, item.created_at, item.decided_at) for item in items} == {
        (reapplied, first, "Northside", "pending", START + timedelta(days=1), None),
        (rejected, second, "Northside", "rejected", START, START + timedelta(hours=1)),
    }


@pytest.mark.asyncio
async def test_a_cancelled_reapplication_does_not_bring_back_the_older_rejection(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    await _apply(session, fellowship_id, applicant, "rejected", START, START + timedelta(hours=1))
    cancelled = await _apply(session, fellowship_id, applicant, "cancelled", START + timedelta(days=1), START + timedelta(days=2))

    assert await _latest(session, applicant) == [(cancelled, "cancelled")]


@pytest.mark.asyncio
async def test_attempts_created_at_the_same_instant_resolve_to_the_highest_id(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    ids = [await _apply(session, fellowship_id, applicant, "rejected", START, START) for _ in range(3)]

    assert await _latest(session, applicant) == [(max(ids), "rejected")]


@pytest.mark.asyncio
async def test_latest_application_skips_deleted_rows_and_dissolved_fellowships(applicant_world) -> None:
    session, owner, applicant = applicant_world
    kept, dissolved = await _fellowship(session, owner), await _fellowship(session, owner)
    visible = await _apply(session, kept, applicant, "rejected", START, START)
    deleted = await _apply(session, kept, applicant, "rejected", START + timedelta(days=1), START + timedelta(days=1))
    await _apply(session, dissolved, applicant, "rejected", START, START)
    await session.fetchval("UPDATE fellowship.application SET is_deleted = true WHERE id = $1 RETURNING id", deleted)
    await FellowshipRepository(session).dissolve_fellowship(dissolved)

    assert await _latest(session, applicant) == [(visible, "rejected")]


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", [False, True], ids=["active", "departed"])
async def test_a_membership_that_began_after_the_rejection_supersedes_it(applicant_world, ended: bool) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    await _apply(session, fellowship_id, applicant, "rejected", START, START + timedelta(hours=1))
    await _membership(session, fellowship_id, applicant, created_at=START + timedelta(days=1), ended=ended)

    assert await _latest(session, applicant) == []


@pytest.mark.asyncio
async def test_a_former_member_rejected_on_reapplying_still_sees_the_result(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    await _membership(session, fellowship_id, applicant, created_at=START, ended=True)
    rejected = await _apply(session, fellowship_id, applicant, "rejected", START + timedelta(days=1), START + timedelta(days=2))

    assert await _latest(session, applicant) == [(rejected, "rejected")]


async def _is_dismissed(session: Session, application_id: UUID) -> bool:
    return await session.fetchval("SELECT applicant_dismissed_at IS NOT NULL FROM fellowship.application WHERE id = $1", application_id)


@pytest.mark.asyncio
async def test_dismissal_marks_only_the_named_attempt_and_keeps_the_first_time(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    older = await _apply(session, fellowship_id, applicant, "rejected", START, START)
    latest = await _apply(session, fellowship_id, applicant, "rejected", START + timedelta(days=1), START + timedelta(days=1))
    repository = FellowshipAdmissionRepository(session)

    await repository.dismiss_rejected_application(application_id=latest, dismissed_at=START + timedelta(days=2))
    await repository.dismiss_rejected_application(application_id=latest, dismissed_at=START + timedelta(days=3))

    assert (await _is_dismissed(session, older), await _is_dismissed(session, latest)) == (False, True)
    items = await repository.list_latest_applications_of_user(applicant.id)
    assert [(item.id, item.applicant_dismissed_at) for item in items] == [(latest, START + timedelta(days=2))]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "approved", "cancelled"])
async def test_only_a_rejected_attempt_can_be_marked_dismissed(applicant_world, status: str) -> None:
    session, owner, applicant = applicant_world
    application_id = await _apply(session, await _fellowship(session, owner), applicant, status, START)

    await FellowshipAdmissionRepository(session).dismiss_rejected_application(application_id=application_id, dismissed_at=START)
    assert await _is_dismissed(session, application_id) is False

    with pytest.raises(CheckViolationError):
        await session.fetchval("UPDATE fellowship.application SET applicant_dismissed_at = now() WHERE id = $1 RETURNING id", application_id)


async def _standing(session: Session, fellowship_id: UUID, person: EndUser) -> tuple[str, UUID | None]:
    relation = await FellowshipAdmissionRepository(session).get_relation(fellowship_id=fellowship_id, user_id=person.id)
    return relation.standing.value, relation.current_application_id


@pytest.mark.asyncio
async def test_relation_reads_only_the_named_person_and_fellowship(applicant_world) -> None:
    session, owner, applicant = applicant_world
    other = await _end_user(session, "Other")
    first, second = await _fellowship(session, owner), await _fellowship(session, owner)
    rejected = await _apply(session, first, applicant, "rejected", START, START)
    await _apply(session, second, applicant, "pending", START + timedelta(days=1))
    await _apply(session, first, other, "pending", START + timedelta(days=2))

    assert await _standing(session, first, applicant) == ("rejected", rejected)
    assert await _standing(session, first, owner) == ("member", None)
    assert await _standing(session, second, other) == ("unavailable", None)
    assert await _standing(session, uuid4(), applicant) == ("unavailable", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("ended, standing", [(False, "member"), (True, "membership_ended")])
async def test_a_direct_admission_after_a_rejection_decides_the_standing_even_once_it_ended(applicant_world, ended: bool, standing: str) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    await _apply(session, fellowship_id, applicant, "rejected", START, START + timedelta(hours=1))
    await _membership(session, fellowship_id, applicant, created_at=START + timedelta(days=1), ended=ended)

    assert await _standing(session, fellowship_id, applicant) == (standing, None)


@pytest.mark.asyncio
async def test_the_standing_uses_the_newest_membership_and_the_newest_attempt(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    await _membership(session, fellowship_id, applicant, created_at=START, ended=True)
    await _membership(session, fellowship_id, applicant, created_at=START + timedelta(days=2), ended=True)
    await _apply(session, fellowship_id, applicant, "rejected", START + timedelta(days=1), START + timedelta(days=1))
    assert await _standing(session, fellowship_id, applicant) == ("membership_ended", None)

    latest = await _apply(session, fellowship_id, applicant, "rejected", START + timedelta(days=3), START + timedelta(days=3))
    assert await _standing(session, fellowship_id, applicant) == ("rejected", latest)

    await _membership(session, fellowship_id, applicant, created_at=START + timedelta(days=4), ended=False)
    assert await _standing(session, fellowship_id, applicant) == ("member", None)


@pytest.mark.asyncio
async def test_a_deleted_attempt_leaves_no_relation(applicant_world) -> None:
    session, owner, applicant = applicant_world
    fellowship_id = await _fellowship(session, owner)
    deleted = await _apply(session, fellowship_id, applicant, "rejected", START, START)
    await session.fetchval("UPDATE fellowship.application SET is_deleted = true WHERE id = $1 RETURNING id", deleted)

    assert await _standing(session, fellowship_id, applicant) == ("unavailable", None)
