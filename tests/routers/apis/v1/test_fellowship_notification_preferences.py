"""HTTP seam for per-Fellowship notification preferences (ROO-143).

Runs the real preference service next to the real Group, departure, and admission services over
shared in-memory persistence, so a role change, departure, or rejoin made through one route changes
what the next preference route shows.
"""

import inspect
from uuid import UUID

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from portal.application.fellowship.fellowship_notification_preference_service import FellowshipNotificationPreferenceService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, FellowshipRole
from portal.domain.fellowship.entities import FellowshipNotificationPreference
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_notification_preferences as notifications_router_module
from portal.routers.apis.v1 import router as app_router
from portal.routers.apis.v1.fellowship_notification_preferences import get_notification_preferences, update_notification_preferences
from portal.serializers.apis.v1.fellowship_notification_preferences import UpdateNotificationPreferencesRequest
from tests.routers.apis.v1.test_fellowship_groups import expect_error
from tests.routers.apis.v1.test_fellowship_lifecycle import World as LifecycleWorld

EVERYONE = ["announcements", "schedule_changes", "comments", "prayers", "group_and_role_changes"]
MANAGERS = [*EVERYONE, "applications", "awaiting_group_leader", "care_requests"]


class StubPreferenceRepository:
    """In-memory preferences keyed by membership; only current memberships are visible, as with the soft-delete join."""

    def __init__(self, fellowships):
        self.fellowships = fellowships
        self.rows: dict[UUID, FellowshipNotificationPreference] = {}
        self.writes = 0

    def _current(self) -> set[UUID]:
        return {item.id for item in self.fellowships.memberships.values()}

    async def get_preference(self, membership_id: UUID):
        return self.rows.get(membership_id) if membership_id in self._current() else None

    async def save_preference(self, preference: FellowshipNotificationPreference) -> None:
        self.writes += 1
        self.rows[preference.membership_id] = preference


class World(LifecycleWorld):
    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.preference_rows = StubPreferenceRepository(self.fellowships)
        self.preferences = FellowshipNotificationPreferenceService(
            end_user_repository=self.end_users, fellowship_repository=self.fellowships, group_repository=self.groups, preference_repository=self.preference_rows
        )

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        self.monkeypatch.setattr(notifications_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    async def read(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await get_notification_preferences(fellowship_id=fellowship_id or self.fellowship_id, preference_service=self.preferences)
        return response.model_dump(mode="json", by_alias=True)

    async def update(self, actor: EndUser, fellowship_id: UUID | None = None, **body):
        self.act_as(actor)
        response = await update_notification_preferences(
            fellowship_id=fellowship_id or self.fellowship_id,
            request=UpdateNotificationPreferencesRequest.model_validate(body),
            preference_service=self.preferences,
        )
        return response.model_dump(mode="json", by_alias=True)


def switches(payload) -> dict[str, bool]:
    return {item["category"]: item["enabled"] for item in payload["categories"]}


def all_on(categories: list[str]) -> dict[str, bool]:
    return dict.fromkeys(categories, True)


# --- Defaults and role gates ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_eligible_category_starts_enabled_and_push_starts_unpaused(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    payload = await world.read(member)

    assert payload == {"fellowshipId": str(world.fellowship_id), "paused": False, "categories": [{"category": name, "enabled": True} for name in EVERYONE]}
    assert world.preference_rows.writes == 0


@pytest.mark.asyncio
async def test_management_categories_show_only_to_eligible_roles(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader)

    assert switches(await world.read(world.owner)) == all_on(MANAGERS)
    assert switches(await world.read(admin)) == all_on(MANAGERS)
    assert switches(await world.read(leader)) == all_on([*EVERYONE, "care_requests"])


@pytest.mark.asyncio
async def test_a_member_cannot_switch_a_category_their_role_does_not_receive(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.update(member, categories={"applications": False}), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.update(member, categories={"care_requests": False}), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.update(member, categories={"awaiting_group_leader": False}), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.update(member, categories={"everything": False}), 400, FellowshipErrorCode.INVALID_NOTIFICATION_CATEGORY)
    with pytest.raises(ValidationError):
        await world.update(member, comments=False)
    assert world.preference_rows.writes == 0


@pytest.mark.asyncio
async def test_a_stepped_down_group_leader_loses_the_care_switch_but_gets_their_choice_back_when_reappointed(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    other_leader = world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader)
    await world.assign(world.owner, group_id, other_leader)
    await world.change_role(world.owner, other_leader, "group_leader")
    await world.update(leader, categories={"care_requests": False})

    await world.change_role(world.owner, leader, "member")
    assert switches(await world.read(leader)) == all_on(EVERYONE)
    await expect_error(world.update(leader, categories={"care_requests": True}), 403, FellowshipErrorCode.PERMISSION_DENIED)

    await world.change_role(world.owner, leader, "group_leader")
    assert switches(await world.read(leader))["care_requests"] is False


# --- Switches and pause --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_comment_and_prayer_switches_are_separate(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    off_comments = await world.update(member, categories={"comments": False})
    off_prayers = await world.update(member, categories={"prayers": False, "comments": True})

    assert switches(off_comments) == {**all_on(EVERYONE), "comments": False}
    assert switches(off_prayers) == {**all_on(EVERYONE), "prayers": False}
    assert await world.read(member) == off_prayers


@pytest.mark.asyncio
async def test_pausing_keeps_each_switch_and_does_not_limit_access(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mia")
    await world.update(member, categories={"comments": False})

    paused = await world.update(member, paused=True)

    assert paused["paused"] is True
    assert switches(paused) == {**all_on(EVERYONE), "comments": False}
    assert world.in_fellowship(member)
    # Still a member: the directory answers (empty while Unassigned, ROO-190) instead of refusing.
    assert (await world.members(member))["visibleScope"] == "none"
    assert "Mia" in [item["displayName"] for item in (await world.members(world.owner))["items"]]
    resumed = await world.update(member, paused=False)
    assert resumed["paused"] is False and switches(resumed) == switches(paused)


@pytest.mark.asyncio
async def test_an_empty_or_repeated_update_writes_nothing_new(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    assert await world.update(member) == await world.read(member)
    assert world.preference_rows.writes == 0
    first = await world.update(member, paused=True)
    again = await world.update(member, paused=True)
    assert first == again and world.preference_rows.writes == 1


# --- Independent End user/Fellowship pairs -------------------------------------------------


@pytest.mark.asyncio
async def test_each_end_user_and_fellowship_pair_is_independent(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    member = world.member_with_role(FellowshipRole.MEMBER)
    world.fellowships.memberships[(other_fellowship, member.id)] = world.membership_of(member).model_copy(
        update={"id": UUID(int=7), "fellowship_id": other_fellowship}
    )
    neighbour = world.member_with_role(FellowshipRole.MEMBER)

    await world.update(member, paused=True, categories={"announcements": False})

    assert (await world.read(member, other_fellowship)) == {
        "fellowshipId": str(other_fellowship),
        "paused": False,
        "categories": [{"category": name, "enabled": True} for name in EVERYONE],
    }
    assert (await world.read(neighbour))["paused"] is False
    assert switches(await world.read(neighbour)) == all_on(EVERYONE)


@pytest.mark.asyncio
async def test_outsiders_and_departed_members_have_no_preferences_and_a_rejoin_starts_from_defaults(monkeypatch) -> None:
    world = World(monkeypatch)
    outsider = world.end_users.add()
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.update(member, paused=True)

    await expect_error(world.read(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.update(outsider, paused=True), 403, FellowshipErrorCode.NOT_MEMBER)
    await world.leave(member)
    await expect_error(world.read(member), 403, FellowshipErrorCode.NOT_MEMBER)

    await world.join(member, await world.invite(world.owner))
    assert (await world.read(member))["paused"] is False


@pytest.mark.asyncio
async def test_updates_lock_the_fellowship_like_other_membership_writes(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    before = world.fellowships.locks.count(world.fellowship_id)

    await world.update(member, paused=True)

    assert world.fellowships.locks.count(world.fellowship_id) == before + 1
    await expect_error(world.update(member, UUID(int=0), paused=True), 404, FellowshipErrorCode.NOT_FOUND)


# --- Scope boundaries ----------------------------------------------------------------------


def test_preferences_cannot_reach_devices_os_permission_or_the_daily_reminder() -> None:
    dependencies = set(inspect.signature(FellowshipNotificationPreferenceService.__init__).parameters) - {"self"}

    assert dependencies == {"end_user_repository", "fellowship_repository", "group_repository", "preference_repository"}


@pytest.mark.asyncio
async def test_there_is_no_notification_inbox_or_read_state(monkeypatch) -> None:
    world = World(monkeypatch)
    payload = await world.read(world.owner)

    assert set(payload) == {"fellowshipId", "paused", "categories"}
    assert all(set(item) == {"category", "enabled"} for item in payload["categories"])
    mounted = FastAPI()
    mounted.include_router(app_router)
    paths = mounted.openapi()["paths"]
    assert {path: sorted(methods) for path, methods in paths.items() if "notification" in path} == {
        "/fellowships/{fellowship_id}/notification-preferences": ["get", "patch"]
    }
