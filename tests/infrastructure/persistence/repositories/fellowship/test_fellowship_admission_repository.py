"""FellowshipAdmissionRepository reads and writes against real PostgreSQL (rolled back after each test)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from portal.application.fellowship.commands import IssueInvitationCommand, JoinByInvitationCommand
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import EndUsers

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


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
    if await db_session.fetchval("SELECT to_regclass('fellowship.application') IS NULL"):
        pytest.skip("ROO-125 tables are not migrated yet (docs/migrations/roo-125-fellowship-invitations-checklist.md)")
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
