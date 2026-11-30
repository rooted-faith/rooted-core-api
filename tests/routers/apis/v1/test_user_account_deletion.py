"""HTTP seam for End-user account deletion (ROO-148): the real AccountDeletionService over in-memory rows."""

from uuid import UUID, uuid4

import pytest

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.auth.commands import LogoutCommand
from portal.domain.app.constants import AccountErrorCode
from portal.domain.app.entities import ContributionCounts, EndUser, GroupAwaitingLeader, OwnedFellowship
from portal.exceptions.responses import ConflictErrorException, UnauthorizedException
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import user as user_router_module
from portal.routers.apis.v1.user import delete_account, get_account_deletion_impact

FELLOWSHIP_ID, GROUP_ID = uuid4(), uuid4()


class StubEndUsers:
    def __init__(self, end_user: EndUser):
        self.by_auth = {end_user.auth_user_id: end_user}

    async def get_by_auth_user_id(self, auth_user_id: UUID):
        return self.by_auth.get(auth_user_id)


class StubFellowships:
    def __init__(self):
        self.locked: list[UUID] = []

    async def lock_fellowship(self, fellowship_id: UUID) -> bool:
        self.locked.append(fellowship_id)
        return True


class StubDeletion:
    """One End user's deletion-relevant rows, and a log of what was deleted."""

    def __init__(self, end_users: StubEndUsers, *, owns: bool = False, admin: bool = False):
        self.end_users = end_users
        self.owned = [OwnedFellowship(id=FELLOWSHIP_ID, name="Northside")] if owns else []
        self.admin = admin
        self.deleted: list[str] = []

    async def list_fellowship_ids(self, end_user_id: UUID) -> list[UUID]:
        return [FELLOWSHIP_ID]

    async def lock_end_user(self, end_user_id: UUID) -> None:
        self.deleted.append("locked")

    async def list_owned_fellowships(self, end_user_id: UUID) -> list[OwnedFellowship]:
        return self.owned

    async def list_groups_awaiting_leader(self, end_user_id: UUID) -> list[GroupAwaitingLeader]:
        return [GroupAwaitingLeader(fellowship_id=FELLOWSHIP_ID, fellowship_name="Northside", group_id=GROUP_ID, group_name="Friday")]

    async def count_contributions(self, end_user_id: UUID) -> ContributionCounts:
        return ContributionCounts(posts=3, shares=1, prayer_requests=2, comments=5, announcements=4, gatherings=1)

    async def delete_personal_publications(self, end_user_id: UUID) -> None:
        self.deleted.append("publications")

    async def delete_end_user(self, end_user_id: UUID) -> None:
        self.deleted.append("end_user")
        self.end_users.by_auth = {key: value for key, value in self.end_users.by_auth.items() if value.id != end_user_id}

    async def is_platform_admin(self, auth_user_id: UUID) -> bool:
        return self.admin

    async def delete_credential(self, auth_user_id: UUID) -> None:
        self.deleted.append("credential")

    async def revoke_session_family(self, *, auth_user_id: UUID, family_id: UUID) -> None:
        self.deleted.append(f"family:{family_id}")


class RecordingSessions:
    def __init__(self):
        self.logouts: list[LogoutCommand] = []

    async def logout_member(self, command: LogoutCommand) -> None:
        self.logouts.append(command)


class World:
    def __init__(self, monkeypatch, **deletion_options):
        self.end_user = EndUser(id=uuid4(), auth_user_id=uuid4())
        self.end_users = StubEndUsers(self.end_user)
        self.fellowships = StubFellowships()
        self.deletion = StubDeletion(self.end_users, **deletion_options)
        self.sessions = RecordingSessions()
        self.service = AccountDeletionService(end_user_repository=self.end_users, fellowship_repository=self.fellowships, deletion_repository=self.deletion)
        self.family_id = uuid4()
        context = UserContext(user_id=self.end_user.auth_user_id, token="access-token", token_payload={"family_id": str(self.family_id)})
        monkeypatch.setattr(user_router_module, "get_user_context", lambda: context)

    async def delete(self):
        return await delete_account(account_deletion_service=self.service, refresh_token_service=self.sessions)


@pytest.mark.asyncio
async def test_impact_explains_what_is_removed_retained_and_blocking(monkeypatch) -> None:
    world = World(monkeypatch, owns=True)

    payload = (await get_account_deletion_impact(account_deletion_service=world.service)).model_dump(mode="json", by_alias=True)

    assert payload == {
        "canDelete": False,
        "ownedFellowships": [{"id": str(FELLOWSHIP_ID), "name": "Northside"}],
        "groupsAwaitingLeader": [{"fellowshipId": str(FELLOWSHIP_ID), "fellowshipName": "Northside", "groupId": str(GROUP_ID), "groupName": "Friday"}],
        "removed": {"posts": 3, "shares": 1, "prayerRequests": 2, "comments": 5},
        "retained": {"announcements": 4, "gatherings": 1},
    }


@pytest.mark.asyncio
async def test_an_owner_gets_a_state_conflict_and_stays_signed_in(monkeypatch) -> None:
    world = World(monkeypatch, owns=True)

    with pytest.raises(ConflictErrorException) as raised:
        await world.delete()

    assert raised.value.error_code == AccountErrorCode.OWNS_FELLOWSHIPS.value
    assert world.deletion.deleted == ["locked"]
    assert world.sessions.logouts == []


@pytest.mark.asyncio
async def test_deletion_deletes_everything_and_signs_the_app_out(monkeypatch) -> None:
    world = World(monkeypatch)

    await world.delete()

    assert world.fellowships.locked == [FELLOWSHIP_ID]
    assert world.deletion.deleted == ["locked", "publications", "end_user", "credential"]
    assert [command.access_token for command in world.sessions.logouts] == ["access-token"]
    with pytest.raises(UnauthorizedException):
        await get_account_deletion_impact(account_deletion_service=world.service)


@pytest.mark.asyncio
async def test_a_shared_admin_credential_is_kept_and_only_this_session_is_revoked(monkeypatch) -> None:
    world = World(monkeypatch, admin=True)

    await world.delete()

    assert world.deletion.deleted == ["locked", "publications", "end_user", f"family:{world.family_id}"]
    assert len(world.sessions.logouts) == 1
