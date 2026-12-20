"""HTTP seam for Fellowship invitations and admission applications, with the real admission service."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import ApplicationStatus, FellowshipDiscoverability, FellowshipErrorCode, FellowshipRole
from portal.domain.fellowship.entities import (
    Fellowship,
    FellowshipApplication,
    FellowshipApplicationSummary,
    FellowshipInvitation,
    FellowshipMembership,
    FellowshipRelation,
)
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_admission as admission_router_module
from portal.routers.apis.v1.fellowship_admission import (
    approve_application,
    dismiss_application_result,
    get_my_fellowship_status,
    issue_invitation,
    join_by_invitation,
    list_applications,
    list_invitations,
    list_my_applications,
    reject_application,
    resolve_invitation,
    revoke_invitation,
    withdraw_application,
)
from portal.serializers.apis.v1.fellowship_admission import IssueInvitationRequest, JoinByInvitationRequest
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings, StubFellowshipRepository

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class StubEndUsers:
    def __init__(self):
        self.by_auth: dict[UUID, EndUser] = {}

    def add(self) -> EndUser:
        end_user = EndUser(id=uuid4(), auth_user_id=uuid4())
        self.by_auth[end_user.auth_user_id] = end_user
        return end_user

    async def get_by_auth_user_id(self, auth_user_id: UUID):
        return self.by_auth.get(auth_user_id)


class StubAdmissionRepository:
    def __init__(self, fellowships: StubFellowshipRepository | None = None):
        self.fellowships = fellowships or StubFellowshipRepository()
        self.invitations: dict[UUID, FellowshipInvitation] = {}
        self.applications: dict[UUID, FellowshipApplication] = {}
        self.dismissed: dict[UUID, datetime] = {}
        self.restrictions: set[tuple[UUID, UUID]] = set()
        self.display_names: dict[UUID, str] = {}

    def _with_creator(self, invitation: FellowshipInvitation) -> FellowshipInvitation:
        return invitation.model_copy(update={"creator_display_name": self.display_names.get(invitation.created_by_user_id)})

    async def insert_invitation(self, payload: dict) -> None:
        invitation = FellowshipInvitation.model_validate(payload)
        self.invitations[invitation.id] = invitation

    async def get_invitation(self, *, fellowship_id: UUID, invitation_id: UUID):
        invitation = self.invitations.get(invitation_id)
        if invitation is None or invitation.fellowship_id != fellowship_id:
            return None
        return self._with_creator(invitation)

    async def get_invitation_by_token(self, token: str):
        invitation = next((item for item in self.invitations.values() if item.token == token), None)
        return None if invitation is None else self._with_creator(invitation)

    async def list_active_invitations(self, fellowship_id: UUID, *, now: datetime):
        items = [
            self._with_creator(item) for item in self.invitations.values() if item.fellowship_id == fellowship_id and item.status_at(now).value == "active"
        ]
        return sorted(items, key=lambda item: item.created_at, reverse=True)

    async def get_active_permanent_invitation(self, *, fellowship_id: UUID, admission_policy):
        return next(
            (
                self._with_creator(item)
                for item in self.invitations.values()
                if item.fellowship_id == fellowship_id
                and item.admission_policy == admission_policy
                and item.validity.value == "permanent"
                and item.revoked_at is None
            ),
            None,
        )

    async def revoke_invitation(self, *, invitation_id: UUID, revoked_at: datetime, revoked_by_user_id: UUID) -> None:
        self.invitations[invitation_id] = self.invitations[invitation_id].model_copy(update={"revoked_at": revoked_at})

    async def increment_usage_count(self, invitation_id: UUID) -> None:
        invitation = self.invitations[invitation_id]
        self.invitations[invitation_id] = invitation.model_copy(update={"usage_count": invitation.usage_count + 1})

    async def insert_application(self, payload: dict) -> None:
        application = FellowshipApplication.model_validate(payload)
        self.applications[application.id] = application

    async def get_application(self, *, fellowship_id: UUID, application_id: UUID):
        application = self.applications.get(application_id)
        return application if application is not None and application.fellowship_id == fellowship_id else None

    async def get_application_of_user(self, *, application_id: UUID, user_id: UUID):
        application = self.applications.get(application_id)
        return application if application is not None and application.user_id == user_id else None

    async def get_pending_application(self, *, fellowship_id: UUID, user_id: UUID):
        return next(
            (
                item
                for item in self.applications.values()
                if item.fellowship_id == fellowship_id and item.user_id == user_id and item.status == ApplicationStatus.PENDING
            ),
            None,
        )

    async def list_applications(self, *, fellowship_id: UUID, status):
        items = [item for item in self.applications.values() if item.fellowship_id == fellowship_id and (status is None or item.status == status)]
        return sorted(items, key=lambda item: item.created_at)

    async def list_latest_applications_of_user(self, user_id: UUID):
        # Selection rules are proven against PostgreSQL in test_fellowship_admission_repository.py.
        latest: dict[UUID, FellowshipApplication] = {}
        for item in self.applications.values():
            if item.user_id == user_id and (item.fellowship_id not in latest or item.created_at >= latest[item.fellowship_id].created_at):
                latest[item.fellowship_id] = item
        return [
            FellowshipApplicationSummary(
                fellowship_name=self.fellowships.fellowships[item.fellowship_id].name, applicant_dismissed_at=self.dismissed.get(item.id), **item.model_dump()
            )
            for item in latest.values()
            if item.fellowship_id in self.fellowships.fellowships and (item.fellowship_id, user_id) not in self.fellowships.memberships
        ]

    async def get_relation(self, *, fellowship_id: UUID, user_id: UUID) -> FellowshipRelation:
        # Keeps no membership history order; which event is the latest is proven against PostgreSQL.
        attempts = [item for item in self.applications.values() if item.fellowship_id == fellowship_id and item.user_id == user_id]
        latest = attempts[-1] if attempts else None
        active = (fellowship_id, user_id) in self.fellowships.memberships
        ended = any(item[:2] == (fellowship_id, user_id) for item in getattr(self.fellowships, "ended", []))
        return FellowshipRelation(
            user_id=user_id,
            fellowship_is_dissolved=fellowship_id not in self.fellowships.fellowships,
            membership_began_at=START if active or ended else None,
            membership_is_active=active,
            application_id=latest and latest.id,
            application_status=latest and latest.status,
            application_created_at=latest and latest.created_at,
            application_decided_by_user_id=latest and latest.decided_by_user_id,
            application_dismissed_at=latest and self.dismissed.get(latest.id),
        )

    async def decide_application(self, *, application_id: UUID, status, decided_at: datetime, decided_by_user_id) -> None:
        self.applications[application_id] = self.applications[application_id].model_copy(
            update={"status": status, "decided_at": decided_at, "decided_by_user_id": decided_by_user_id}
        )

    async def dismiss_rejected_application(self, *, application_id: UUID, dismissed_at: datetime) -> None:
        self.dismissed.setdefault(application_id, dismissed_at)

    async def has_active_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID) -> bool:
        return (fellowship_id, user_id) in self.restrictions


class World:
    """One Fellowship with an Owner, plus helpers to act as any End user through the HTTP handlers."""

    def __init__(self, monkeypatch, *, max_active_members: int = 50):
        self.monkeypatch = monkeypatch
        self.clock = Clock(START)
        self.end_users = StubEndUsers()
        self.fellowships = StubFellowshipRepository()
        self.admission = StubAdmissionRepository(self.fellowships)
        self.capacity = StubCapacitySettings(max_active_members=max_active_members)
        tokens = iter(f"token-{index}" for index in range(1000))
        self.service = FellowshipAdmissionService(
            end_user_repository=self.end_users,
            fellowship_repository=self.fellowships,
            admission_repository=self.admission,
            capacity_settings=self.capacity,
            clock=self.clock,
            token_factory=lambda: next(tokens),
        )
        self.fellowship_id = uuid4()
        self.fellowships.fellowships[self.fellowship_id] = Fellowship(
            id=self.fellowship_id, name="Northside", discoverability=FellowshipDiscoverability.PRIVATE
        )
        self.owner = self.member_with_role(FellowshipRole.OWNER)
        self.admission.display_names[self.owner.id] = "Grace"

    def member_with_role(self, role: FellowshipRole, fellowship_id: UUID | None = None) -> EndUser:
        end_user = self.end_users.add()
        target = fellowship_id or self.fellowship_id
        self.fellowships.memberships[(target, end_user.id)] = FellowshipMembership(
            id=uuid4(), fellowship_id=target, user_id=end_user.id, role=role, covenant_accepted_at=START
        )
        return end_user

    def act_as(self, end_user: EndUser) -> None:
        self.monkeypatch.setattr(admission_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    def another_fellowship(self, name: str) -> tuple[UUID, EndUser]:
        fellowship_id = uuid4()
        self.fellowships.fellowships[fellowship_id] = Fellowship(id=fellowship_id, name=name, discoverability=FellowshipDiscoverability.PRIVATE)
        return fellowship_id, self.member_with_role(FellowshipRole.OWNER, fellowship_id=fellowship_id)

    async def issue(self, actor: EndUser, fellowship_id: UUID | None = None, **body):
        self.act_as(actor)
        response = await issue_invitation(
            fellowship_id=fellowship_id or self.fellowship_id, request=IssueInvitationRequest(**body), admission_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def list_invitations(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await list_invitations(fellowship_id=fellowship_id or self.fellowship_id, admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def revoke(self, actor: EndUser, invitation_id: str, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await revoke_invitation(fellowship_id=fellowship_id or self.fellowship_id, invitation_id=UUID(invitation_id), admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def resolve(self, actor: EndUser, token: str):
        self.act_as(actor)
        response = await resolve_invitation(token=token, admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def join(self, actor: EndUser, token: str, covenant_accepted: bool = True):
        self.act_as(actor)
        response = await join_by_invitation(token=token, request=JoinByInvitationRequest(covenant_accepted=covenant_accepted), admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def list_applications(self, actor: EndUser, status: str | None = "pending"):
        self.act_as(actor)
        response = await list_applications(fellowship_id=self.fellowship_id, status=status, admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def approve(self, actor: EndUser, application_id: str, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await approve_application(
            fellowship_id=fellowship_id or self.fellowship_id, application_id=UUID(application_id), admission_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def reject(self, actor: EndUser, application_id: str, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await reject_application(
            fellowship_id=fellowship_id or self.fellowship_id, application_id=UUID(application_id), admission_service=self.service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def my_applications(self, actor: EndUser) -> list[dict]:
        self.act_as(actor)
        response = await list_my_applications(admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)["items"]

    async def my_status(self, actor: EndUser, fellowship_id: UUID | None = None) -> dict:
        self.act_as(actor)
        response = await get_my_fellowship_status(fellowship_id=fellowship_id or self.fellowship_id, admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def withdraw(self, actor: EndUser, application_id: str):
        self.act_as(actor)
        response = await withdraw_application(application_id=UUID(application_id), admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def dismiss(self, actor: EndUser, application_id: str):
        self.act_as(actor)
        response = await dismiss_application_result(application_id=UUID(application_id), admission_service=self.service)
        return response.model_dump(mode="json", by_alias=True)

    async def apply(self, applicant: EndUser) -> tuple[str, dict]:
        token = (await self.issue(self.owner, admission_policy="approval"))["token"]
        return token, (await self.join(applicant, token))["application"]

    def membership_of(self, end_user: EndUser) -> FellowshipMembership | None:
        return self.fellowships.memberships.get((self.fellowship_id, end_user.id))


async def expect_error(awaitable, status_code: int, error_code: FellowshipErrorCode) -> None:
    with pytest.raises(ApiBaseException) as raised:
        await awaitable
    assert (raised.value.status_code, raised.value.error_code) == (status_code, error_code.value)


@pytest.mark.asyncio
async def test_owner_issues_invitation_valid_for_seven_days_by_default(monkeypatch) -> None:
    world = World(monkeypatch)

    payload = await world.issue(world.owner, admission_policy="direct")

    assert "data" not in payload
    assert payload["fellowshipId"] == str(world.fellowship_id)
    assert payload["token"] == "token-0"
    assert payload["admissionPolicy"] == "direct"
    assert payload["validity"] == "7d"
    assert payload["status"] == "active"
    assert payload["expiresAt"].startswith("2026-12-05T12:00:00")
    assert payload["revokedAt"] is None


@pytest.mark.asyncio
async def test_invitation_validity_choices_are_thirty_days_and_permanent(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    world.admission.display_names[admin.id] = "Admin"

    thirty = await world.issue(admin, admission_policy="approval", validity="30d")
    permanent = await world.issue(admin, admission_policy="direct", validity="permanent")

    assert thirty["expiresAt"].startswith("2026-12-28T12:00:00")
    assert permanent["validity"] == "permanent"
    assert permanent["expiresAt"] is None
    assert permanent["creator"] == {"userId": str(admin.id), "displayName": "Admin"}
    assert permanent["usageCount"] == 0


@pytest.mark.asyncio
async def test_only_owners_and_admins_issue_invitations(monkeypatch) -> None:
    world = World(monkeypatch)
    group_leader = world.member_with_role(FellowshipRole.GROUP_LEADER)
    member = world.member_with_role(FellowshipRole.MEMBER)
    outsider = world.end_users.add()

    await expect_error(world.issue(group_leader, admission_policy="direct"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.issue(member, admission_policy="direct"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.issue(outsider, admission_policy="direct"), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.admission.invitations == {}


@pytest.mark.asyncio
async def test_issue_rejects_unknown_policy_and_validity(monkeypatch) -> None:
    world = World(monkeypatch)

    await expect_error(world.issue(world.owner, admission_policy="open"), 400, FellowshipErrorCode.INVALID_ADMISSION_POLICY)
    await expect_error(world.issue(world.owner, admission_policy="direct", validity="90d"), 400, FellowshipErrorCode.INVALID_INVITATION_VALIDITY)


@pytest.mark.asyncio
async def test_issue_trims_and_returns_invitation_name(monkeypatch) -> None:
    world = World(monkeypatch)

    payload = await world.issue(world.owner, admission_policy="approval", validity="30d", name=" Sunday newcomers ")

    assert payload["name"] == "Sunday newcomers"
    assert world.admission.invitations[UUID(payload["id"])].name == "Sunday newcomers"


@pytest.mark.asyncio
async def test_issue_rejects_blank_or_too_long_invitation_name(monkeypatch) -> None:
    world = World(monkeypatch)

    with pytest.raises(ApiBaseException) as blank:
        await world.issue(world.owner, admission_policy="direct", name="   ")
    assert blank.value.status_code == 422

    with pytest.raises(ApiBaseException) as too_long:
        await world.issue(world.owner, admission_policy="direct", name="x" * 41)
    assert too_long.value.status_code == 422
    assert world.admission.invitations == {}


@pytest.mark.asyncio
async def test_list_and_revoke_keep_invitation_name_and_preview_omits_it(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval", name="Church website")

    listed = await world.list_invitations(world.owner)
    assert listed["items"][0]["name"] == "Church website"

    preview = await world.resolve(invitee, issued["token"])
    assert "name" not in preview

    revoked = await world.revoke(world.owner, issued["id"])
    assert revoked["name"] == "Church website"
    assert revoked["status"] == "revoked"


@pytest.mark.asyncio
async def test_managers_list_active_invitations_newest_first(monkeypatch) -> None:
    world = World(monkeypatch)
    older = await world.issue(world.owner, admission_policy="direct")
    world.clock.now = START + timedelta(days=1)
    newer = await world.issue(world.owner, admission_policy="approval", validity="permanent")
    world.clock.now = START + timedelta(days=7)

    payload = await world.list_invitations(world.owner)

    assert [item["id"] for item in payload["items"]] == [newer["id"]]
    assert payload["items"][0]["status"] == "active"
    assert older["id"] not in {item["id"] for item in payload["items"]}


@pytest.mark.asyncio
async def test_members_cannot_list_or_revoke_invitations(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    issued = await world.issue(world.owner, admission_policy="direct")

    await expect_error(world.list_invitations(member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.revoke(member, issued["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.resolve(member, issued["token"]))["viewerState"] == "member"


@pytest.mark.asyncio
async def test_revoking_invalidates_the_token_shared_by_link_and_qr(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")

    preview = await world.resolve(invitee, issued["token"])
    assert preview == {
        "fellowshipId": str(world.fellowship_id),
        "fellowshipName": "Northside",
        "fellowshipDescription": None,
        "admissionPolicy": "approval",
        "expiresAt": issued["expiresAt"],
        "viewerState": "can_join",
    }

    world.clock.now = START + timedelta(hours=1)
    revoked = await world.revoke(world.owner, issued["id"])
    assert revoked["status"] == "revoked"
    assert revoked["revokedAt"].startswith("2026-11-28T13:00:00")

    again = await world.revoke(world.owner, issued["id"])
    assert again["revokedAt"] == revoked["revokedAt"]
    await expect_error(world.resolve(invitee, issued["token"]), 410, FellowshipErrorCode.INVITATION_REVOKED)


@pytest.mark.asyncio
async def test_resolve_distinguishes_expired_and_unknown_tokens_on_the_server_clock(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="direct")

    world.clock.now = START + timedelta(days=7) - timedelta(seconds=1)
    assert (await world.resolve(invitee, issued["token"]))["viewerState"] == "can_join"

    world.clock.now = START + timedelta(days=7)
    await expect_error(world.resolve(invitee, issued["token"]), 410, FellowshipErrorCode.INVITATION_EXPIRED)
    await expect_error(world.resolve(invitee, "no-such-token"), 404, FellowshipErrorCode.INVITATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_invitation_ids_from_another_fellowship_are_not_found(monkeypatch) -> None:
    world = World(monkeypatch)
    other_id = uuid4()
    world.fellowships.fellowships[other_id] = Fellowship(id=other_id, name="Elsewhere", discoverability=FellowshipDiscoverability.PRIVATE)
    world.fellowships.memberships[(other_id, world.owner.id)] = FellowshipMembership(
        id=uuid4(), fellowship_id=other_id, user_id=world.owner.id, role=FellowshipRole.OWNER, covenant_accepted_at=START
    )
    foreign = await world.issue(world.owner, admission_policy="direct")

    await expect_error(world.revoke(world.owner, foreign["id"], fellowship_id=other_id), 404, FellowshipErrorCode.INVITATION_NOT_FOUND)
    assert (await world.list_invitations(world.owner, fellowship_id=other_id))["items"] == []


@pytest.mark.asyncio
async def test_direct_invitation_admits_an_unassigned_member_after_explicit_covenant(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="direct")
    world.clock.now = START + timedelta(hours=2)

    await expect_error(world.join(invitee, issued["token"], covenant_accepted=False), 400, FellowshipErrorCode.COVENANT_REQUIRED)
    assert world.membership_of(invitee) is None

    payload = await world.join(invitee, issued["token"])

    assert payload["outcome"] == "admitted"
    assert payload["application"] is None
    assert payload["fellowship"]["id"] == str(world.fellowship_id)
    assert payload["fellowship"]["role"] == "member"
    assert payload["fellowship"]["covenantAcceptedAt"].startswith("2026-11-28T14:00:00")
    assert world.membership_of(invitee).role == FellowshipRole.MEMBER


@pytest.mark.asyncio
async def test_one_direct_invitation_admits_several_people_until_capacity(monkeypatch) -> None:
    world = World(monkeypatch, max_active_members=3)
    issued = await world.issue(world.owner, admission_policy="direct")
    first, second, third = world.end_users.add(), world.end_users.add(), world.end_users.add()

    assert (await world.join(first, issued["token"]))["outcome"] == "admitted"
    assert (await world.join(second, issued["token"]))["outcome"] == "admitted"
    await expect_error(world.join(third, issued["token"]), 409, FellowshipErrorCode.FULL)
    await expect_error(world.join(first, issued["token"]), 409, FellowshipErrorCode.ALREADY_MEMBER)
    assert world.membership_of(third) is None


@pytest.mark.asyncio
async def test_expired_and_revoked_invitations_cannot_be_used_to_join(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    expiring = await world.issue(world.owner, admission_policy="direct")
    revoked = await world.issue(world.owner, admission_policy="approval", validity="permanent")
    await world.revoke(world.owner, revoked["id"])
    world.clock.now = START + timedelta(days=8)

    await expect_error(world.join(invitee, expiring["token"]), 410, FellowshipErrorCode.INVITATION_EXPIRED)
    await expect_error(world.join(invitee, revoked["token"]), 410, FellowshipErrorCode.INVITATION_REVOKED)
    assert world.membership_of(invitee) is None
    assert world.admission.applications == {}


@pytest.mark.asyncio
async def test_removed_person_cannot_reenter_until_restriction_is_lifted(monkeypatch) -> None:
    world = World(monkeypatch)
    removed = world.end_users.add()
    world.admission.restrictions.add((world.fellowship_id, removed.id))
    direct = await world.issue(world.owner, admission_policy="direct")
    approval = await world.issue(world.owner, admission_policy="approval")

    assert (await world.resolve(removed, direct["token"]))["viewerState"] == "reentry_restricted"
    await expect_error(world.join(removed, direct["token"]), 409, FellowshipErrorCode.REENTRY_RESTRICTED)
    await expect_error(world.join(removed, approval["token"]), 409, FellowshipErrorCode.REENTRY_RESTRICTED)

    world.admission.restrictions.clear()
    assert (await world.join(removed, direct["token"]))["fellowship"]["role"] == "member"


@pytest.mark.asyncio
async def test_approval_invitation_queues_one_application_per_person(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")

    payload = await world.join(invitee, issued["token"])

    assert payload["outcome"] == "pending_approval"
    assert payload["fellowship"] is None
    assert payload["application"]["status"] == "pending"
    assert payload["application"]["userId"] == str(invitee.id)
    assert world.membership_of(invitee) is None
    assert (await world.resolve(invitee, issued["token"]))["viewerState"] == "pending_application"
    await expect_error(world.join(invitee, issued["token"]), 409, FellowshipErrorCode.APPLICATION_PENDING)
    assert len(world.admission.applications) == 1


@pytest.mark.asyncio
async def test_owner_approves_application_into_unassigned_membership(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    application = (await world.join(invitee, issued["token"]))["application"]

    queued = await world.list_applications(world.owner)
    assert [item["id"] for item in queued["items"]] == [application["id"]]

    world.clock.now = START + timedelta(days=1)
    approved = await world.approve(world.owner, application["id"])

    assert approved["status"] == "approved"
    assert approved["decidedAt"].startswith("2026-11-29T12:00:00")
    membership = world.membership_of(invitee)
    assert membership.role == FellowshipRole.MEMBER
    assert membership.covenant_accepted_at == START
    assert (await world.list_applications(world.owner))["items"] == []
    assert [item["status"] for item in (await world.list_applications(world.owner, status="all"))["items"]] == ["approved"]
    await expect_error(world.approve(world.owner, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)


@pytest.mark.asyncio
async def test_approval_checks_capacity_when_admitting_not_when_applying(monkeypatch) -> None:
    world = World(monkeypatch, max_active_members=2)
    issued = await world.issue(world.owner, admission_policy="approval")
    first, second = world.end_users.add(), world.end_users.add()
    first_application = (await world.join(first, issued["token"]))["application"]
    second_application = (await world.join(second, issued["token"]))["application"]

    await world.approve(world.owner, first_application["id"])
    await expect_error(world.approve(world.owner, second_application["id"]), 409, FellowshipErrorCode.FULL)

    assert world.membership_of(second) is None
    assert [item["id"] for item in (await world.list_applications(world.owner))["items"]] == [second_application["id"]]


@pytest.mark.asyncio
async def test_application_survives_invitation_revocation_and_can_be_rejected(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    admin = world.member_with_role(FellowshipRole.ADMIN)
    issued = await world.issue(world.owner, admission_policy="approval")
    application = (await world.join(invitee, issued["token"]))["application"]
    await world.revoke(world.owner, issued["id"])

    rejected = await world.reject(admin, application["id"])

    assert rejected["status"] == "rejected"
    assert world.membership_of(invitee) is None
    await expect_error(world.approve(world.owner, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)


@pytest.mark.asyncio
async def test_rejected_applicant_may_apply_again_through_a_valid_invitation(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    first = (await world.join(invitee, issued["token"]))["application"]
    await world.reject(world.owner, first["id"])

    second = (await world.join(invitee, issued["token"]))["application"]

    assert second["id"] != first["id"]
    assert second["status"] == "pending"


@pytest.mark.asyncio
async def test_direct_admission_cancels_a_pending_application(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    approval = await world.issue(world.owner, admission_policy="approval")
    direct = await world.issue(world.owner, admission_policy="direct")
    application = (await world.join(invitee, approval["token"]))["application"]

    await world.join(invitee, direct["token"])

    assert (await world.list_applications(world.owner))["items"] == []
    assert [item["status"] for item in (await world.list_applications(world.owner, status="all"))["items"]] == ["cancelled"]
    await expect_error(world.approve(world.owner, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)


@pytest.mark.asyncio
async def test_approval_refuses_applicant_restricted_after_applying(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    application = (await world.join(invitee, issued["token"]))["application"]
    world.admission.restrictions.add((world.fellowship_id, invitee.id))

    await expect_error(world.approve(world.owner, application["id"]), 409, FellowshipErrorCode.REENTRY_RESTRICTED)
    assert world.membership_of(invitee) is None


@pytest.mark.asyncio
async def test_only_owners_and_admins_review_applications_of_their_own_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    group_leader = world.member_with_role(FellowshipRole.GROUP_LEADER)
    issued = await world.issue(world.owner, admission_policy="approval")
    application = (await world.join(invitee, issued["token"]))["application"]
    other_id = uuid4()
    world.fellowships.fellowships[other_id] = Fellowship(id=other_id, name="Elsewhere", discoverability=FellowshipDiscoverability.PRIVATE)
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_id)

    await expect_error(world.list_applications(group_leader), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.approve(group_leader, application["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.reject(invitee, application["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.approve(other_owner, application["id"], fellowship_id=other_id), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)
    assert world.membership_of(invitee) is None


@pytest.mark.asyncio
async def test_list_applications_rejects_unknown_status_filter(monkeypatch) -> None:
    world = World(monkeypatch)

    await expect_error(world.list_applications(world.owner, status="waiting"), 400, FellowshipErrorCode.INVALID_APPLICATION_STATUS)


@pytest.mark.asyncio
async def test_rejected_result_stays_listed_until_a_new_application_replaces_it(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    first = (await world.join(applicant, issued["token"]))["application"]
    world.clock.now = START + timedelta(hours=1)
    await world.reject(world.owner, first["id"])

    rejected = await world.my_applications(applicant)
    assert [(item["id"], item["status"], item["decidedAt"]) for item in rejected] == [(first["id"], "rejected", "2026-11-28T13:00:00Z")]

    world.clock.now = START + timedelta(hours=2)
    second = (await world.join(applicant, issued["token"]))["application"]

    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(second["id"], "pending")]


@pytest.mark.asyncio
async def test_my_applications_lists_pending_before_rejected_and_the_latest_change_first(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    applied = []
    for hour, name in enumerate(("Pending early", "Rejected last", "Rejected first", "Pending late")):
        world.clock.now = START + timedelta(hours=hour)
        fellowship_id, owner = world.another_fellowship(name)
        issued = await world.issue(owner, fellowship_id=fellowship_id, admission_policy="approval")
        applied.append((owner, fellowship_id, (await world.join(applicant, issued["token"]))["application"]["id"]))
    for hour, index in ((10, 2), (11, 1)):
        world.clock.now = START + timedelta(hours=hour)
        owner, fellowship_id, application_id = applied[index]
        await world.reject(owner, application_id, fellowship_id=fellowship_id)

    names = [item["fellowshipName"] for item in await world.my_applications(applicant)]

    assert names == ["Pending late", "Pending early", "Rejected last", "Rejected first"]


@pytest.mark.asyncio
async def test_my_applications_omits_admitted_and_cancelled_attempts(monkeypatch) -> None:
    world = World(monkeypatch)
    approved, cancelled, former = world.end_users.add(), world.end_users.add(), world.end_users.add()
    approval = await world.issue(world.owner, admission_policy="approval")
    direct = await world.issue(world.owner, admission_policy="direct")
    for applicant in (approved, former):
        application = (await world.join(applicant, approval["token"]))["application"]
        await world.approve(world.owner, application["id"])
    await world.join(cancelled, approval["token"])
    await world.join(cancelled, direct["token"])
    for departed in (cancelled, former):
        del world.fellowships.memberships[(world.fellowship_id, departed.id)]

    assert await world.my_applications(approved) == []
    assert await world.my_applications(cancelled) == []
    assert await world.my_applications(former) == []


@pytest.mark.asyncio
async def test_my_applications_never_shows_other_applicants_and_opens_no_manager_route(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant, other = world.end_users.add(), world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    mine = (await world.join(applicant, issued["token"]))["application"]
    theirs = (await world.join(other, issued["token"]))["application"]

    assert [item["id"] for item in await world.my_applications(applicant)] == [mine["id"]]
    assert [item["id"] for item in await world.my_applications(other)] == [theirs["id"]]
    assert await world.my_applications(world.owner) == []
    await expect_error(world.list_applications(applicant), 403, FellowshipErrorCode.NOT_MEMBER)


@pytest.mark.asyncio
async def test_my_applications_omits_a_dissolved_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval")
    application = (await world.join(applicant, issued["token"]))["application"]
    await world.reject(world.owner, application["id"])
    del world.fellowships.fellowships[world.fellowship_id]

    assert await world.my_applications(applicant) == []


@pytest.mark.asyncio
async def test_withdrawn_application_leaves_the_applicant_list_and_can_no_longer_be_decided(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    world.clock.now = START + timedelta(hours=1)

    withdrawn = await world.withdraw(applicant, application["id"])

    assert withdrawn == {**application, "status": "cancelled", "decidedAt": "2026-11-28T13:00:00Z"}
    assert await world.my_applications(applicant) == []
    assert (await world.list_applications(world.owner))["items"] == []
    await expect_error(world.approve(world.owner, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    await expect_error(world.reject(world.owner, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    assert world.membership_of(applicant) is None


@pytest.mark.asyncio
async def test_repeated_withdrawal_returns_the_first_result(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    first = await world.withdraw(applicant, application["id"])
    world.clock.now = START + timedelta(hours=1)

    assert await world.withdraw(applicant, application["id"]) == first


@pytest.mark.asyncio
async def test_only_the_applicant_withdraws_an_application(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant, stranger = world.end_users.add(), world.end_users.add()
    _, application = await world.apply(applicant)

    await expect_error(world.withdraw(stranger, application["id"]), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)
    await expect_error(world.withdraw(world.owner, application["id"]), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)
    await expect_error(world.withdraw(applicant, str(uuid4())), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)

    assert (await world.approve(world.owner, application["id"]))["status"] == "approved"


@pytest.mark.asyncio
async def test_withdrawal_after_approval_reports_the_membership_and_keeps_it(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    await world.approve(world.owner, application["id"])

    await expect_error(world.withdraw(applicant, application["id"]), 409, FellowshipErrorCode.ALREADY_MEMBER)
    assert world.membership_of(applicant) is not None
    assert [item["status"] for item in (await world.list_applications(world.owner, status="all"))["items"]] == ["approved"]

    # Once that membership has ended, the attempt is still approved rather than withdrawn.
    del world.fellowships.memberships[(world.fellowship_id, applicant.id)]
    await expect_error(world.withdraw(applicant, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)


@pytest.mark.asyncio
async def test_withdrawal_after_rejection_is_refused_and_keeps_the_result(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    await world.reject(world.owner, application["id"])

    await expect_error(world.withdraw(applicant, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(application["id"], "rejected")]


@pytest.mark.asyncio
async def test_direct_admission_of_a_pending_applicant_is_never_reported_as_a_withdrawal(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    direct = await world.issue(world.owner, admission_policy="direct")
    await world.join(applicant, direct["token"])

    await expect_error(world.withdraw(applicant, application["id"]), 409, FellowshipErrorCode.ALREADY_MEMBER)
    assert world.membership_of(applicant) is not None

    del world.fellowships.memberships[(world.fellowship_id, applicant.id)]
    await expect_error(world.withdraw(applicant, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)


@pytest.mark.asyncio
async def test_reapplying_after_withdrawal_is_a_new_attempt_that_a_stale_withdrawal_cannot_touch(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    token, first = await world.apply(applicant)
    withdrawn = await world.withdraw(applicant, first["id"])
    world.clock.now = START + timedelta(hours=1)

    second = (await world.join(applicant, token))["application"]

    assert second["id"] != first["id"]
    assert await world.withdraw(applicant, first["id"]) == withdrawn
    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(second["id"], "pending")]
    await expect_error(world.approve(world.owner, first["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    assert (await world.approve(world.owner, second["id"]))["status"] == "approved"


@pytest.mark.asyncio
async def test_reapplying_after_withdrawal_still_passes_every_admission_rule(monkeypatch) -> None:
    world = World(monkeypatch, max_active_members=1)
    applicant = world.end_users.add()
    token, application = await world.apply(applicant)
    await world.withdraw(applicant, application["id"])

    await expect_error(world.join(applicant, token, covenant_accepted=False), 400, FellowshipErrorCode.COVENANT_REQUIRED)
    world.admission.restrictions.add((world.fellowship_id, applicant.id))
    await expect_error(world.join(applicant, token), 409, FellowshipErrorCode.REENTRY_RESTRICTED)
    world.admission.restrictions.clear()
    direct = await world.issue(world.owner, admission_policy="direct")
    await expect_error(world.join(applicant, direct["token"]), 409, FellowshipErrorCode.FULL)
    reapplied = (await world.join(applicant, token))["application"]
    await expect_error(world.approve(world.owner, reapplied["id"]), 409, FellowshipErrorCode.FULL)
    await world.withdraw(applicant, reapplied["id"])
    world.clock.now = START + timedelta(days=7)
    await expect_error(world.join(applicant, token), 410, FellowshipErrorCode.INVITATION_EXPIRED)


@pytest.mark.asyncio
async def test_withdrawal_in_a_dissolved_fellowship_is_not_found(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    del world.fellowships.fellowships[world.fellowship_id]

    await expect_error(world.withdraw(applicant, application["id"]), 404, FellowshipErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_dismissed_result_leaves_only_the_applicants_list(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    rejected = await world.reject(world.owner, application["id"])
    assert [item["id"] for item in await world.my_applications(applicant)] == [application["id"]]

    assert await world.dismiss(applicant, application["id"]) == rejected

    assert await world.my_applications(applicant) == []
    assert (await world.list_applications(world.owner, status="rejected"))["items"] == [rejected]


@pytest.mark.asyncio
async def test_repeated_dismissal_returns_the_same_result(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    await world.reject(world.owner, application["id"])
    first = await world.dismiss(applicant, application["id"])
    world.clock.now = START + timedelta(hours=1)

    assert await world.dismiss(applicant, application["id"]) == first
    assert await world.my_applications(applicant) == []


@pytest.mark.asyncio
async def test_only_the_applicant_dismisses_a_result(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant, stranger = world.end_users.add(), world.end_users.add()
    _, application = await world.apply(applicant)
    await world.reject(world.owner, application["id"])

    await expect_error(world.dismiss(stranger, application["id"]), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)
    await expect_error(world.dismiss(world.owner, application["id"]), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)
    await expect_error(world.dismiss(applicant, str(uuid4())), 404, FellowshipErrorCode.APPLICATION_NOT_FOUND)

    assert [item["id"] for item in await world.my_applications(applicant)] == [application["id"]]


@pytest.mark.asyncio
async def test_dismissing_a_pending_application_neither_hides_nor_cancels_it(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)

    await expect_error(world.dismiss(applicant, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_REJECTED)

    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(application["id"], "pending")]
    assert (await world.approve(world.owner, application["id"]))["status"] == "approved"


@pytest.mark.asyncio
async def test_withdrawn_and_approved_attempts_have_no_result_to_dismiss(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    token, withdrawn = await world.apply(applicant)
    await world.withdraw(applicant, withdrawn["id"])
    approved = (await world.join(applicant, token))["application"]
    await world.approve(world.owner, approved["id"])

    for application in (withdrawn, approved):
        await expect_error(world.dismiss(applicant, application["id"]), 409, FellowshipErrorCode.APPLICATION_NOT_REJECTED)
    assert world.membership_of(applicant) is not None


@pytest.mark.asyncio
async def test_a_stale_dismissal_hides_neither_a_new_attempt_nor_its_decision(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    token, old = await world.apply(applicant)
    await world.reject(world.owner, old["id"])
    world.clock.now = START + timedelta(hours=1)
    new = (await world.join(applicant, token))["application"]

    assert (await world.dismiss(applicant, old["id"]))["id"] == old["id"]
    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(new["id"], "pending")]

    await world.reject(world.owner, new["id"])
    await world.dismiss(applicant, old["id"])
    assert [(item["id"], item["status"]) for item in await world.my_applications(applicant)] == [(new["id"], "rejected")]


@pytest.mark.asyncio
async def test_dismissing_an_old_rejection_keeps_a_later_membership(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    await world.reject(world.owner, application["id"])
    direct = await world.issue(world.owner, admission_policy="direct")
    await world.join(applicant, direct["token"])

    assert (await world.dismiss(applicant, application["id"]))["status"] == "rejected"
    assert world.membership_of(applicant) is not None


@pytest.fixture
def http_client():
    """The admission routers on a FastAPI app with the repo's error envelope, backed by a World's real service."""
    from dependency_injector import providers
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from portal.container import Container
    from portal.exceptions.api_error_response import api_exception_response
    from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.fellowship_admission"])
    app = FastAPI()
    app.include_router(admission_router_module.router, prefix="/api/v1/fellowships")
    app.include_router(admission_router_module.invitation_router, prefix="/api/v1/fellowship-invitations")
    app.include_router(admission_router_module.application_router, prefix="/api/v1/fellowship-applications")
    app.dependency_overrides.update({dependency.dependency: lambda: None for dependency in WRITE_RATE_LIMITERS})

    @app.exception_handler(ApiBaseException)
    async def handle(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    def build(world: World) -> TestClient:
        container.fellowship_admission_service.override(providers.Object(world.service))
        return TestClient(app)

    yield build
    container.unwire()


@pytest.mark.asyncio
async def test_http_join_parses_snake_case_body_and_renders_state_errors_as_json(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="direct")
    client = http_client(world)
    world.act_as(invitee)

    joined = client.post(f"/api/v1/fellowship-invitations/{issued['token']}/join", json={"covenant_accepted": True})
    assert joined.status_code == 200
    assert joined.json()["outcome"] == "admitted"
    assert joined.json()["fellowship"]["role"] == "member"

    again = client.post(f"/api/v1/fellowship-invitations/{issued['token']}/join", json={"covenant_accepted": True})
    assert (again.status_code, again.json()["error_code"]) == (409, "FELLOWSHIP_ALREADY_MEMBER")

    world.clock.now = START + timedelta(days=7)
    expired = client.get(f"/api/v1/fellowship-invitations/{issued['token']}")
    assert (expired.status_code, expired.json()["error_code"]) == (410, "FELLOWSHIP_INVITATION_EXPIRED")


@pytest.mark.asyncio
async def test_http_manager_routes_issue_list_and_revoke(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    client = http_client(world)
    world.act_as(world.owner)
    base = f"/api/v1/fellowships/{world.fellowship_id}"

    issued = client.post(f"{base}/invitations", json={"admission_policy": "approval", "name": " Sunday newcomers "})
    assert issued.status_code == 200
    assert issued.json()["validity"] == "7d"
    assert issued.json()["name"] == "Sunday newcomers"
    assert issued.json()["creator"] == {"userId": str(world.owner.id), "displayName": "Grace"}
    assert issued.json()["usageCount"] == 0
    assert client.get(f"{base}/invitations").json()["items"][0]["name"] == "Sunday newcomers"
    revoked = client.post(f"{base}/invitations/{issued.json()['id']}/revoke")
    assert revoked.json()["status"] == "revoked"
    assert revoked.json()["name"] == "Sunday newcomers"
    assert revoked.json()["usageCount"] == 0
    assert client.get(f"{base}/invitations").json() == {"items": []}
    assert client.get(f"{base}/applications", params={"status": "all"}).json() == {"items": []}


@pytest.mark.asyncio
async def test_http_applicant_without_any_fellowship_reads_only_the_public_application_fields(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="approval", name="Internal label")
    application = (await world.join(applicant, issued["token"]))["application"]
    client = http_client(world)
    world.act_as(applicant)

    response = client.get("/api/v1/fellowship-applications")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "id": application["id"],
                "fellowshipId": str(world.fellowship_id),
                "fellowshipName": "Northside",
                "status": "pending",
                "createdAt": "2026-11-28T12:00:00Z",
                "decidedAt": None,
            }
        ]
    }


@pytest.mark.asyncio
async def test_http_my_applications_requires_a_signed_in_end_user(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    client = http_client(world)

    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: None)
    assert client.get("/api/v1/fellowship-applications").status_code == 401

    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: UserContext(user_id=uuid4()))
    assert client.get("/api/v1/fellowship-applications").status_code == 401


@pytest.mark.asyncio
async def test_http_withdraw_returns_the_cancelled_application_and_state_errors_as_json(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    applicant, stranger = world.end_users.add(), world.end_users.add()
    token, application = await world.apply(applicant)
    client = http_client(world)
    path = f"/api/v1/fellowship-applications/{application['id']}/withdraw"

    world.act_as(stranger)
    foreign = client.post(path)
    assert (foreign.status_code, foreign.json()["error_code"]) == (404, "FELLOWSHIP_APPLICATION_NOT_FOUND")

    world.act_as(applicant)
    withdrawn = client.post(path)
    assert (withdrawn.status_code, withdrawn.json()) == (200, {**application, "status": "cancelled", "decidedAt": "2026-11-28T12:00:00Z"})
    assert client.post(path).json() == withdrawn.json()
    assert client.get("/api/v1/fellowship-applications").json() == {"items": []}
    assert client.post("/api/v1/fellowship-applications/not-a-uuid/withdraw").status_code == 422

    admitted = (await world.join(applicant, token))["application"]
    await world.approve(world.owner, admitted["id"])
    world.act_as(applicant)
    late = client.post(f"/api/v1/fellowship-applications/{admitted['id']}/withdraw")
    assert (late.status_code, late.json()["error_code"]) == (409, "FELLOWSHIP_ALREADY_MEMBER")

    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: None)
    assert client.post(path).status_code == 401


@pytest.mark.asyncio
async def test_http_dismiss_returns_the_rejected_application_and_state_errors_as_json(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    applicant, stranger = world.end_users.add(), world.end_users.add()
    _, application = await world.apply(applicant)
    client = http_client(world)
    path = f"/api/v1/fellowship-applications/{application['id']}/dismiss"

    world.act_as(applicant)
    early = client.post(path)
    assert (early.status_code, early.json()["error_code"]) == (409, "FELLOWSHIP_APPLICATION_NOT_REJECTED")

    await world.reject(world.owner, application["id"])
    world.act_as(stranger)
    foreign = client.post(path)
    assert (foreign.status_code, foreign.json()["error_code"]) == (404, "FELLOWSHIP_APPLICATION_NOT_FOUND")

    world.act_as(applicant)
    dismissed = client.post(path)
    assert (dismissed.status_code, dismissed.json()) == (200, {**application, "status": "rejected", "decidedAt": "2026-11-28T12:00:00Z"})
    assert client.post(path).json() == dismissed.json()
    assert client.get("/api/v1/fellowship-applications").json() == {"items": []}
    assert client.post("/api/v1/fellowship-applications/not-a-uuid/dismiss").status_code == 422

    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: None)
    assert client.post(path).status_code == 401


def test_my_applications_route_is_mounted_in_the_app_api() -> None:
    from fastapi import FastAPI

    from portal.routers.apis.v1 import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    paths = app.openapi()["paths"]
    assert paths["/api/v1/fellowship-applications"]["get"]["operationId"] == "list_my_fellowship_applications"
    assert paths["/api/v1/fellowships/{fellowship_id}/my-status"]["get"]["operationId"] == "get_my_fellowship_status"
    assert paths["/api/v1/fellowship-applications/{application_id}/withdraw"]["post"]["operationId"] == "withdraw_fellowship_application"
    assert paths["/api/v1/fellowship-applications/{application_id}/dismiss"]["post"]["operationId"] == "dismiss_fellowship_application_result"


@pytest.mark.asyncio
async def test_issue_accepts_missing_name_and_returns_creator_and_usage(monkeypatch) -> None:
    world = World(monkeypatch)

    payload = await world.issue(world.owner, admission_policy="approval", validity="permanent")

    assert payload["name"] is None
    assert payload["creator"] == {"userId": str(world.owner.id), "displayName": "Grace"}
    assert payload["usageCount"] == 0
    assert world.admission.invitations[UUID(payload["id"])].name is None


@pytest.mark.asyncio
async def test_permanent_invitation_conflict_is_per_policy(monkeypatch) -> None:
    world = World(monkeypatch)
    first = await world.issue(world.owner, admission_policy="approval", validity="permanent")
    second_policy = await world.issue(world.owner, admission_policy="direct", validity="permanent")

    await expect_error(world.issue(world.owner, admission_policy="approval", validity="permanent"), 409, FellowshipErrorCode.PERMANENT_INVITATION_EXISTS)
    finite = await world.issue(world.owner, admission_policy="approval", validity="7d")

    listed = await world.list_invitations(world.owner)
    assert {item["id"] for item in listed["items"]} == {first["id"], second_policy["id"], finite["id"]}


@pytest.mark.asyncio
async def test_revoke_releases_permanent_allowance_and_retains_usage(monkeypatch) -> None:
    world = World(monkeypatch)
    invitee = world.end_users.add()
    issued = await world.issue(world.owner, admission_policy="direct", validity="permanent")
    await world.join(invitee, issued["token"])

    revoked = await world.revoke(world.owner, issued["id"])
    assert revoked["status"] == "revoked"
    assert revoked["usageCount"] == 1
    assert (await world.list_invitations(world.owner))["items"] == []

    replacement = await world.issue(world.owner, admission_policy="direct", validity="permanent")
    assert replacement["id"] != issued["id"]
    assert replacement["usageCount"] == 0


@pytest.mark.asyncio
async def test_direct_and_approved_admissions_increment_usage_once(monkeypatch) -> None:
    world = World(monkeypatch)
    direct_invitee = world.end_users.add()
    approval_invitee = world.end_users.add()
    rejected = world.end_users.add()
    direct = await world.issue(world.owner, admission_policy="direct", validity="permanent")
    approval = await world.issue(world.owner, admission_policy="approval", validity="permanent")

    await world.join(direct_invitee, direct["token"])
    pending = (await world.join(approval_invitee, approval["token"]))["application"]
    reject_app = (await world.join(rejected, approval["token"]))["application"]
    await world.reject(world.owner, reject_app["id"])
    await world.approve(world.owner, pending["id"])

    listed = {item["id"]: item for item in (await world.list_invitations(world.owner))["items"]}
    assert listed[direct["id"]]["usageCount"] == 1
    assert listed[approval["id"]]["usageCount"] == 1


@pytest.mark.asyncio
async def test_deleted_creator_redacts_user_id_and_display_name(monkeypatch) -> None:
    world = World(monkeypatch)
    issued = await world.issue(world.owner, admission_policy="approval", validity="7d")
    invitation = world.admission.invitations[UUID(issued["id"])]
    world.admission.invitations[invitation.id] = invitation.model_copy(update={"created_by_user_id": None})
    world.admission.display_names.clear()

    listed = await world.list_invitations(world.owner)
    assert listed["items"][0]["creator"] == {"userId": None, "displayName": None}


@pytest.mark.asyncio
async def test_my_status_follows_the_callers_own_application(monkeypatch) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)

    assert await world.my_status(applicant) == {"fellowshipId": str(world.fellowship_id), "status": "pending", "applicationId": application["id"]}

    await world.reject(world.owner, application["id"])
    assert await world.my_status(applicant) == {"fellowshipId": str(world.fellowship_id), "status": "rejected", "applicationId": application["id"]}

    await world.dismiss(applicant, application["id"])
    assert await world.my_status(applicant) == {"fellowshipId": str(world.fellowship_id), "status": "dismissed", "applicationId": None}


@pytest.mark.asyncio
async def test_my_status_answers_a_stranger_the_same_for_a_real_and_an_unknown_fellowship(monkeypatch) -> None:
    world = World(monkeypatch)
    _, _ = await world.apply(world.end_users.add())
    stranger = world.end_users.add()
    unknown = uuid4()

    assert await world.my_status(stranger) == {"fellowshipId": str(world.fellowship_id), "status": "unavailable", "applicationId": None}
    assert await world.my_status(stranger, unknown) == {"fellowshipId": str(unknown), "status": "unavailable", "applicationId": None}


@pytest.mark.asyncio
async def test_http_my_status_answers_unknown_ids_and_requires_a_signed_in_end_user(monkeypatch, http_client) -> None:
    world = World(monkeypatch)
    applicant = world.end_users.add()
    _, application = await world.apply(applicant)
    client = http_client(world)
    path = f"/api/v1/fellowships/{world.fellowship_id}/my-status"
    unknown = uuid4()

    world.act_as(applicant)
    assert client.get(path).json() == {"fellowshipId": str(world.fellowship_id), "status": "pending", "applicationId": application["id"]}
    missing = client.get(f"/api/v1/fellowships/{unknown}/my-status")
    assert (missing.status_code, missing.json()) == (200, {"fellowshipId": str(unknown), "status": "unavailable", "applicationId": None})
    assert client.get("/api/v1/fellowships/not-a-uuid/my-status").status_code == 422

    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: UserContext(user_id=uuid4()))
    assert client.get(path).status_code == 401
    monkeypatch.setattr(admission_router_module, "get_user_context", lambda: None)
    assert client.get(path).status_code == 401


@pytest.mark.asyncio
async def test_review_membership_is_restricted_in_both_directions(monkeypatch):
    from portal.config import settings

    world = World(monkeypatch)
    reviewer = world.end_users.add()
    outsider = world.end_users.add()
    real, owner = world.another_fellowship("Real")
    synthetic = await world.issue(world.owner, admission_policy="direct")
    normal = await world.issue(owner, fellowship_id=real, admission_policy="approval")
    monkeypatch.setattr(settings, "REVIEW_APPLE_AUTH_ID", str(reviewer.auth_user_id))
    monkeypatch.setattr(settings, "REVIEW_APPLE_FELLOWSHIP_ID", str(world.fellowship_id))
    await expect_error(world.join(outsider, synthetic["token"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.join(reviewer, normal["token"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.join(reviewer, synthetic["token"]))["outcome"] == "admitted"
