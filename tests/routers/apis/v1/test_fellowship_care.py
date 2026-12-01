"""HTTP seam for Member care: own requests, manager acknowledgement/tracking, and clear (ROO-141 / ROO-194).

Runs the real care service next to the real Group, departure, and admission services over shared
in-memory persistence, so a transfer, departure, or archive made through one route changes who the
next care route authorizes.
"""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import CareRequestStatus, FellowshipErrorCode, FellowshipRole
from portal.domain.fellowship.entities import FellowshipCareRequest, FellowshipCareTracking
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_care as care_router_module
from portal.routers.apis.v1.fellowship_care import (
    acknowledge_care_request,
    cancel_care_request,
    clear_care_tracking,
    get_care_record,
    get_my_care_request,
    list_care_records,
    submit_care_request,
    update_care_tracking,
)
from portal.serializers.apis.v1.fellowship_care import UpdateCareTrackingRequest
from tests.routers.apis.v1.test_fellowship_groups import START, expect_error
from tests.routers.apis.v1.test_fellowship_lifecycle import World as LifecycleWorld


class StubCareRepository:
    """In-memory care rows keyed by membership; only current memberships are visible, as with the soft-delete join."""

    def __init__(self, fellowships):
        self.fellowships = fellowships
        self.requests: dict[UUID, FellowshipCareRequest] = {}
        self.tracking: dict[UUID, FellowshipCareTracking] = {}

    def _current(self) -> dict[UUID, UUID]:
        return {item.id: item.fellowship_id for item in self.fellowships.memberships.values()}

    async def get_open_request(self, membership_id: UUID):
        if membership_id not in self._current():
            return None
        return next((item for item in self.requests.values() if item.membership_id == membership_id and item.status == CareRequestStatus.OPEN), None)

    async def insert_request(self, payload: dict) -> None:
        request = FellowshipCareRequest.model_validate(payload)
        self.requests[request.id] = request

    async def cancel_request(self, *, request_id: UUID, cancelled_at) -> None:
        self.requests[request_id] = self.requests[request_id].model_copy(update={"status": CareRequestStatus.CANCELLED, "cancelled_at": cancelled_at})

    async def acknowledge_request(self, *, request_id: UUID, acknowledged_at, acknowledged_by_user_id: UUID) -> None:
        self.requests[request_id] = self.requests[request_id].model_copy(
            update={"acknowledged_at": acknowledged_at, "acknowledged_by_user_id": acknowledged_by_user_id}
        )

    async def get_tracking(self, membership_id: UUID):
        return self.tracking.get(membership_id) if membership_id in self._current() else None

    async def insert_tracking(self, payload: dict) -> None:
        tracking = FellowshipCareTracking.model_validate(payload)
        self.tracking[tracking.membership_id] = tracking

    async def update_tracking(self, *, tracking_id: UUID, status, updated_at, updated_by_user_id: UUID) -> None:
        for membership_id, item in self.tracking.items():
            if item.id == tracking_id:
                self.tracking[membership_id] = item.model_copy(
                    update={"status": status, "status_updated_at": updated_at, "status_updated_by_user_id": updated_by_user_id}
                )

    async def clear_tracking(self, *, tracking_id: UUID) -> None:
        for membership_id, item in list(self.tracking.items()):
            if item.id == tracking_id:
                del self.tracking[membership_id]

    async def list_open_requests(self, fellowship_id: UUID):
        current = self._current()
        return [item for item in self.requests.values() if item.status == CareRequestStatus.OPEN and current.get(item.membership_id) == fellowship_id]

    async def list_tracking(self, fellowship_id: UUID):
        current = self._current()
        return [item for item in self.tracking.values() if current.get(item.membership_id) == fellowship_id]


class RecordingNotifications:
    """Captures care notification publishes so clear-tracking can prove it sends nothing."""

    def __init__(self):
        self.events = []

    def publish(self, event) -> None:
        self.events.append(event)


class World(LifecycleWorld):
    """Lifecycle world plus care routes; the clock moves only when a test calls `tick`."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.now = START
        self.care_rows = StubCareRepository(self.fellowships)
        self.notifications = RecordingNotifications()
        self.care = FellowshipCareService(
            end_user_repository=self.end_users,
            fellowship_repository=self.fellowships,
            group_repository=self.groups,
            care_repository=self.care_rows,
            clock=lambda: self.now,
            notifications=self.notifications,
        )

    def tick(self, minutes: int = 5):
        self.now += timedelta(minutes=minutes)
        return self.now

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        self.monkeypatch.setattr(care_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    async def my_request(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await get_my_care_request(fellowship_id=fellowship_id or self.fellowship_id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)

    async def request_care(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await submit_care_request(fellowship_id=fellowship_id or self.fellowship_id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)

    async def cancel_care(self, actor: EndUser, fellowship_id: UUID | None = None) -> None:
        self.act_as(actor)
        await cancel_care_request(fellowship_id=fellowship_id or self.fellowship_id, care_service=self.care)

    async def care_list(self, actor: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await list_care_records(fellowship_id=fellowship_id or self.fellowship_id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)

    async def care_of(self, actor: EndUser, subject: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await get_care_record(fellowship_id=fellowship_id or self.fellowship_id, user_id=subject.id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)

    async def acknowledge(self, actor: EndUser, subject: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await acknowledge_care_request(fellowship_id=fellowship_id or self.fellowship_id, user_id=subject.id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)

    async def track(self, actor: EndUser, subject: EndUser, status: str, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await update_care_tracking(
            fellowship_id=fellowship_id or self.fellowship_id, user_id=subject.id, request=UpdateCareTrackingRequest(status=status), care_service=self.care
        )
        return response.model_dump(mode="json", by_alias=True)

    async def clear_tracking(self, actor: EndUser, subject: EndUser, fellowship_id: UUID | None = None):
        self.act_as(actor)
        response = await clear_care_tracking(fellowship_id=fellowship_id or self.fellowship_id, user_id=subject.id, care_service=self.care)
        return response.model_dump(mode="json", by_alias=True)


def iso(moment) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def same_moment(value: str, moment) -> bool:
    return value in (iso(moment), moment.isoformat())


def user_ids(payload) -> list[str]:
    return [item["userId"] for item in payload["items"]]


# --- Own requests -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_submits_reads_and_resubmitting_returns_the_same_open_request(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    assert await world.my_request(member) == {"request": None}
    submitted = await world.request_care(member)
    world.tick()
    again = await world.request_care(member)

    assert submitted["status"] == "open" and same_moment(submitted["requestedAt"], START)
    assert submitted["acknowledgedAt"] is None and submitted["acknowledgedByUserId"] is None
    assert again == submitted
    assert (await world.my_request(member))["request"] == submitted
    assert len(world.care_rows.requests) == 1
    assert world.fellowships.locks.count(world.fellowship_id) == 2


@pytest.mark.asyncio
async def test_member_cancels_their_own_request_and_a_new_request_starts_fresh(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader, member)
    first = await world.request_care(member)
    await world.acknowledge(leader, member)

    world.tick()
    await world.cancel_care(member)

    assert await world.my_request(member) == {"request": None}
    assert world.care_rows.requests[UUID(first["id"])].cancelled_at == world.now
    await expect_error(world.cancel_care(member), 404, FellowshipErrorCode.CARE_REQUEST_NOT_FOUND)
    second = await world.request_care(member)
    assert second["id"] != first["id"] and second["acknowledgedAt"] is None


# --- Acknowledgement ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_group_leader_acknowledges_without_cancelling_and_the_first_acknowledgement_stays(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    group_id = await world.grouped(leader, member)
    await world.request_care(member)

    acknowledged_at = world.tick()
    record = await world.acknowledge(leader, member)
    world.tick()
    again = await world.acknowledge(world.owner, member)

    assert record["userId"] == str(member.id) and record["displayName"] == "Mark" and record["groupId"] == group_id
    assert record["request"]["status"] == "open"
    assert same_moment(record["request"]["acknowledgedAt"], acknowledged_at) and record["request"]["acknowledgedByUserId"] == str(leader.id)
    assert again["request"] == record["request"]
    mine = (await world.my_request(member))["request"]
    assert mine["status"] == "open" and mine["acknowledgedByUserId"] == str(leader.id)


@pytest.mark.asyncio
async def test_acknowledging_without_an_open_request_is_not_found(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.acknowledge(world.owner, member), 404, FellowshipErrorCode.CARE_REQUEST_NOT_FOUND)
    await world.request_care(member)
    await world.cancel_care(member)
    await expect_error(world.acknowledge(world.owner, member), 404, FellowshipErrorCode.CARE_REQUEST_NOT_FOUND)


# --- Tracking -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_manager_identifies_a_need_without_any_request_and_records_actor_and_time(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)

    identified = await world.track(admin, member, "pending")
    changed_at = world.tick()
    following = await world.track(world.owner, member, "following_up")

    assert identified["request"] is None
    assert identified["tracking"] == {
        "status": "pending",
        "identifiedAt": identified["tracking"]["identifiedAt"],
        "identifiedByUserId": str(admin.id),
        "updatedAt": identified["tracking"]["updatedAt"],
        "updatedByUserId": str(admin.id),
    }
    assert same_moment(identified["tracking"]["identifiedAt"], START) and same_moment(identified["tracking"]["updatedAt"], START)
    assert following["tracking"]["status"] == "following_up" and following["tracking"]["identifiedByUserId"] == str(admin.id)
    assert same_moment(following["tracking"]["updatedAt"], changed_at) and following["tracking"]["updatedByUserId"] == str(world.owner.id)


@pytest.mark.asyncio
async def test_setting_the_same_tracking_status_again_changes_nothing(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)
    first = await world.track(admin, member, "following_up")

    world.tick()
    again = await world.track(world.owner, member, "following_up")

    assert again["tracking"] == first["tracking"]


@pytest.mark.asyncio
async def test_unknown_tracking_status_is_rejected_before_any_write(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)

    await expect_error(world.track(world.owner, member, "closed"), 400, FellowshipErrorCode.INVALID_CARE_STATUS)
    assert world.care_rows.tracking == {}


@pytest.mark.asyncio
async def test_completing_tracking_never_cancels_or_hides_an_open_request(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    submitted = await world.request_care(member)

    record = await world.track(world.owner, member, "completed")

    assert record["tracking"]["status"] == "completed"
    assert record["request"] == submitted
    assert (await world.my_request(member))["request"] == submitted
    assert user_ids(await world.care_list(world.owner)) == [str(member.id)]


@pytest.mark.asyncio
async def test_requesting_or_cancelling_never_overwrites_manager_tracking(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    tracked = (await world.track(world.owner, member, "following_up"))["tracking"]

    world.tick()
    await world.request_care(member)
    assert (await world.care_of(world.owner, member))["tracking"] == tracked
    world.tick()
    await world.cancel_care(member)
    record = await world.care_of(world.owner, member)

    assert record["tracking"] == tracked and record["request"] is None


@pytest.mark.asyncio
async def test_the_member_never_sees_manager_tracking(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.track(world.owner, member, "pending")

    assert await world.my_request(member) == {"request": None}
    await world.request_care(member)
    assert set((await world.my_request(member))["request"]) == {"id", "status", "requestedAt", "acknowledgedAt", "acknowledgedByUserId"}
    await expect_error(world.care_of(member, member), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_clearing_tracking_leaves_request_and_acknowledgement_untouched(monkeypatch) -> None:
    world = World(monkeypatch)
    leader = world.member_with_role(FellowshipRole.MEMBER, name="Lydia")
    member = world.member_with_role(FellowshipRole.MEMBER, name="Mark")
    group_id = await world.grouped(leader, member)
    await world.request_care(member)
    acknowledged = await world.acknowledge(leader, member)
    await world.track(leader, member, "following_up")
    before_clear_events = len(world.notifications.events)

    record = await world.clear_tracking(leader, member)

    assert record["userId"] == str(member.id) and record["groupId"] == group_id
    assert record["tracking"] is None
    assert record["request"] == acknowledged["request"]
    assert (await world.my_request(member))["request"] == record["request"]
    assert len(world.notifications.events) == before_clear_events
    assert world.fellowships.locks.count(world.fellowship_id) >= 1


@pytest.mark.asyncio
async def test_clearing_tracking_is_idempotent_and_completed_is_not_none(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)
    completed = await world.track(admin, member, "completed")
    assert completed["tracking"]["status"] == "completed"

    cleared = await world.clear_tracking(admin, member)
    again = await world.clear_tracking(world.owner, member)

    assert cleared["tracking"] is None and again == cleared
    assert again["request"] is None
    assert user_ids(await world.care_list(admin)) == []


@pytest.mark.asyncio
async def test_tracking_again_after_clear_identifies_afresh(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    member = world.member_with_role(FellowshipRole.MEMBER)
    first = await world.track(admin, member, "pending")
    await world.clear_tracking(admin, member)

    identified_at = world.tick()
    second = await world.track(world.owner, member, "following_up")

    assert second["tracking"]["status"] == "following_up"
    assert second["tracking"]["identifiedByUserId"] == str(world.owner.id)
    assert same_moment(second["tracking"]["identifiedAt"], identified_at)
    assert second["tracking"]["identifiedAt"] != first["tracking"]["identifiedAt"]


@pytest.mark.asyncio
async def test_group_leader_cannot_clear_outside_their_group_or_self(monkeypatch) -> None:
    world = World(monkeypatch)
    leader_a, leader_b = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    in_b, unassigned = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader_a, name="A")
    await world.grouped(leader_b, in_b, name="B")
    await world.track(world.owner, in_b, "pending")
    await world.track(world.owner, unassigned, "pending")
    await world.track(world.owner, leader_a, "pending")

    await expect_error(world.clear_tracking(leader_a, in_b), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.clear_tracking(leader_a, unassigned), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.clear_tracking(leader_a, leader_a), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.care_of(world.owner, in_b))["tracking"]["status"] == "pending"
    assert (await world.care_of(world.owner, unassigned))["tracking"]["status"] == "pending"
    assert (await world.care_of(world.owner, leader_a))["tracking"]["status"] == "pending"


@pytest.mark.asyncio
async def test_clear_authority_follows_transfer_like_other_care_writes(monkeypatch) -> None:
    world = World(monkeypatch)
    leader_a, leader_b, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    await world.grouped(leader_a, member, name="A")
    group_b = await world.grouped(leader_b, name="B")
    await world.track(leader_a, member, "following_up")

    await world.move(world.owner, member, group_b)

    await expect_error(world.clear_tracking(leader_a, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    record = await world.clear_tracking(leader_b, member)
    assert record["tracking"] is None and record["groupId"] == group_b


@pytest.mark.asyncio
async def test_clearing_after_cancel_leaves_the_cancelled_request_untouched(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    request_id = (await world.request_care(member))["id"]
    await world.acknowledge(world.owner, member)
    await world.track(world.owner, member, "pending")
    await world.cancel_care(member)
    cancelled = world.care_rows.requests[UUID(request_id)]

    record = await world.clear_tracking(world.owner, member)

    assert record["request"] is None and record["tracking"] is None
    assert world.care_rows.requests[UUID(request_id)] == cancelled
    assert cancelled.status == CareRequestStatus.CANCELLED and cancelled.acknowledged_by_user_id == world.owner.id


@pytest.mark.asyncio
async def test_clearing_after_the_member_left_is_not_found(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.track(world.owner, member, "following_up")
    await world.leave(member)

    await expect_error(world.clear_tracking(world.owner, member), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)


# --- Who manages whom ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_and_admin_list_the_whole_fellowship_and_group_leaders_only_their_group(monkeypatch) -> None:
    world = World(monkeypatch)
    admin = world.member_with_role(FellowshipRole.ADMIN)
    leader_a, leader_b = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    in_a, in_b, unassigned, quiet = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(4))
    await world.grouped(leader_a, in_a, quiet, name="A")
    await world.grouped(leader_b, in_b, name="B")
    for person in (in_a, in_b, unassigned, leader_a, admin):
        await world.request_care(person)

    assert set(user_ids(await world.care_list(world.owner))) == {str(person.id) for person in (in_a, in_b, unassigned, leader_a, admin)}
    assert set(user_ids(await world.care_list(admin))) == {str(person.id) for person in (in_a, in_b, unassigned, leader_a)}
    assert user_ids(await world.care_list(leader_a)) == [str(in_a.id)]
    assert user_ids(await world.care_list(leader_b)) == [str(in_b.id)]


@pytest.mark.asyncio
async def test_group_leader_cannot_read_acknowledge_or_track_outside_their_group(monkeypatch) -> None:
    world = World(monkeypatch)
    leader_a, leader_b = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    in_b, unassigned = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader_a, name="A")
    await world.grouped(leader_b, in_b, name="B")
    for person in (in_b, unassigned):
        await world.request_care(person)
        await expect_error(world.care_of(leader_a, person), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.acknowledge(leader_a, person), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.track(leader_a, person, "pending"), 403, FellowshipErrorCode.PERMISSION_DENIED)

    assert all(item.acknowledged_at is None for item in world.care_rows.requests.values())
    assert world.care_rows.tracking == {}


@pytest.mark.asyncio
async def test_ordinary_members_read_and_manage_nobody_elses_care(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member, peer = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    await world.grouped(leader, member, peer)
    await world.request_care(peer)

    await expect_error(world.care_list(member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.care_of(member, peer), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.acknowledge(member, peer), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.track(member, peer, "pending"), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_managers_cannot_acknowledge_or_track_their_own_care(monkeypatch) -> None:
    world = World(monkeypatch)
    await world.request_care(world.owner)

    await expect_error(world.acknowledge(world.owner, world.owner), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.track(world.owner, world.owner, "pending"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert user_ids(await world.care_list(world.owner)) == []


@pytest.mark.asyncio
async def test_non_members_and_unknown_subjects_are_refused(monkeypatch) -> None:
    world = World(monkeypatch)
    outsider = world.end_users.add()
    stranger = world.end_users.add()

    await expect_error(world.request_care(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.my_request(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_list(outsider), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_of(world.owner, stranger), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    await expect_error(world.track(world.owner, stranger, "pending"), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    await expect_error(world.request_care(world.owner, fellowship_id=uuid4()), 404, FellowshipErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_care_authority_never_crosses_fellowships(monkeypatch) -> None:
    world = World(monkeypatch)
    other_fellowship = world.add_fellowship("Southside")
    other_owner = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.request_care(member)

    await expect_error(world.care_list(other_owner), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_of(other_owner, member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_of(other_owner, member, fellowship_id=other_fellowship), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    assert user_ids(await world.care_list(other_owner, fellowship_id=other_fellowship)) == []


# --- Membership changes take effect at once -----------------------------------------------


@pytest.mark.asyncio
async def test_transfer_moves_care_authority_to_the_new_group_leader(monkeypatch) -> None:
    world = World(monkeypatch)
    leader_a, leader_b, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    await world.grouped(leader_a, member, name="A")
    group_b = await world.grouped(leader_b, name="B")
    await world.request_care(member)
    await world.track(leader_a, member, "following_up")

    await world.move(world.owner, member, group_b)

    await expect_error(world.care_of(leader_a, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert user_ids(await world.care_list(leader_a)) == []
    record = await world.care_of(leader_b, member)
    assert record["groupId"] == group_b and record["request"]["status"] == "open" and record["tracking"]["status"] == "following_up"


@pytest.mark.asyncio
async def test_transfer_out_of_any_group_routes_care_to_owners_and_admins_only(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    await world.grouped(leader, member)
    await world.request_care(member)

    await world.move(world.owner, member, None)

    await expect_error(world.care_of(leader, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert user_ids(await world.care_list(world.owner)) == [str(member.id)]


@pytest.mark.asyncio
async def test_archiving_a_group_ends_its_leaders_care_authority(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, member = world.member_with_role(FellowshipRole.MEMBER), world.member_with_role(FellowshipRole.MEMBER)
    group_id = await world.grouped(leader, member)
    await world.request_care(member)

    await world.archive_group(world.owner, group_id)

    await expect_error(world.care_list(leader), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.acknowledge(leader, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    record = await world.care_of(world.owner, member)
    assert record["groupId"] is None and record["request"]["status"] == "open"


@pytest.mark.asyncio
async def test_departure_removes_care_records_from_every_view_and_a_rejoin_starts_with_none(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.request_care(member)
    await world.track(world.owner, member, "following_up")

    await world.leave(member)

    assert user_ids(await world.care_list(world.owner)) == []
    await expect_error(world.care_of(world.owner, member), 404, FellowshipErrorCode.MEMBER_NOT_FOUND)
    await expect_error(world.my_request(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await world.join(member, await world.invite(world.owner))
    assert await world.my_request(member) == {"request": None}
    record = await world.care_of(world.owner, member)
    assert record["request"] is None and record["tracking"] is None


@pytest.mark.asyncio
async def test_a_removed_group_leader_loses_care_access_immediately(monkeypatch) -> None:
    world = World(monkeypatch)
    leader, co_leader, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(3))
    await world.grouped(leader, member)
    await world.assign(world.owner, (await world.groups_list(world.owner))["items"][0]["id"], co_leader)
    await world.change_role(world.owner, co_leader, "group_leader")
    await world.request_care(member)

    await world.remove(world.owner, leader)

    await expect_error(world.care_list(leader), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_of(leader, member), 403, FellowshipErrorCode.NOT_MEMBER)
    assert user_ids(await world.care_list(co_leader)) == [str(member.id)]


@pytest.mark.asyncio
async def test_demoting_a_group_leader_or_an_admin_ends_their_care_authority_at_once(monkeypatch) -> None:
    world = World(monkeypatch)
    admin, leader, co_leader, member = (world.member_with_role(FellowshipRole.MEMBER) for _ in range(4))
    await world.change_role(world.owner, admin, "admin")
    group_id = await world.grouped(leader, member)
    await world.assign(world.owner, group_id, co_leader)
    await world.change_role(world.owner, co_leader, "group_leader")
    await world.request_care(member)

    await world.change_role(world.owner, leader, "member")
    await world.change_role(world.owner, admin, "member")

    for demoted in (leader, admin):
        await expect_error(world.care_list(demoted), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.acknowledge(demoted, member), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert user_ids(await world.care_list(co_leader)) == [str(member.id)]


@pytest.mark.asyncio
async def test_dissolution_ends_every_care_read_and_write(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    await world.request_care(member)

    await world.dissolve(world.owner)

    await expect_error(world.my_request(member), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.care_list(world.owner), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.request_care(member), 404, FellowshipErrorCode.NOT_FOUND)
    await expect_error(world.cancel_care(member), 404, FellowshipErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_a_sole_manager_can_request_care_but_nobody_else_can_act_on_it(monkeypatch) -> None:
    world = World(monkeypatch)
    member = world.member_with_role(FellowshipRole.MEMBER)
    submitted = await world.request_care(world.owner)

    assert (await world.my_request(world.owner))["request"] == submitted
    assert user_ids(await world.care_list(world.owner)) == []
    await expect_error(world.care_list(member), 403, FellowshipErrorCode.PERMISSION_DENIED)
