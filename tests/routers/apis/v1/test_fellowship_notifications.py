"""Committed Fellowship events delivered as pushes (ROO-150).

Real Fellowship services run behind the HTTP handlers over shared in-memory persistence. They publish
into an outbox; `deliver` plays the part of the request middleware after a successful commit and runs
the real dispatcher and the real push service against a controlled gateway. So every assertion is about
who the committed change reached, with which copy and payload, given the state at delivery.
"""

from dataclasses import dataclass
from uuid import UUID

import pytest

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_notification_dispatcher import FellowshipNotificationDispatcher
from portal.application.fellowship.fellowship_notification_preference_service import FellowshipNotificationPreferenceService
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.push.push_service import PushService
from portal.domain.app.entities import ContributionCounts, EndUser, GroupAwaitingLeader
from portal.domain.fellowship.constants import FellowshipErrorCode, FellowshipRole
from portal.domain.push.constants import DeliveryStatus
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_care as care_router_module
from portal.routers.apis.v1 import fellowship_notification_preferences as preferences_router_module
from portal.routers.apis.v1 import user as user_router_module
from portal.routers.apis.v1.fellowship import list_fellowships
from portal.routers.apis.v1.fellowship_admission import (
    approve_application,
    dismiss_application_result,
    list_my_applications,
    reject_application,
    withdraw_application,
)
from portal.routers.apis.v1.fellowship_care import submit_care_request
from portal.routers.apis.v1.fellowship_notification_preferences import update_notification_preferences
from portal.routers.apis.v1.user import delete_account
from portal.serializers.apis.v1.fellowship_notification_preferences import UpdateNotificationPreferencesRequest
from tests.application.push.test_push_service import StubDeviceRepository, StubNotificationRepository, StubPushGateway
from tests.routers.apis.v1.test_fellowship_gathering_changes import apply_occurrence, apply_rule
from tests.routers.apis.v1.test_fellowship_gatherings import CHURCH, dated, weekly
from tests.routers.apis.v1.test_fellowship_groups import START, expect_error
from tests.routers.apis.v1.test_fellowship_notification_preferences import StubPreferenceRepository
from tests.routers.apis.v1.test_fellowship_prayers_and_comments import World as PrayerWorld
from tests.routers.apis.v1.test_fellowship_publications import two_groups


class Outbox:
    """Stands in for the post-commit publisher: holds events until the test "commits"."""

    def __init__(self):
        self.queued = []

    def publish(self, event) -> None:
        self.queued.append(event)


class ListingPreferences(StubPreferenceRepository):
    async def list_preferences(self, fellowship_id: UUID):
        current = {item.id for item in self.fellowships.memberships.values() if item.fellowship_id == fellowship_id}
        return [row for membership_id, row in self.rows.items() if membership_id in current]


class LeaderDeletion:
    """Deletion rows for a sole Group Leader: deleting ends their membership, so the Group awaits a leader."""

    def __init__(self, world: "World", group_id: str):
        self.world, self.group_id = world, UUID(group_id)

    async def list_fellowship_ids(self, end_user_id: UUID) -> list[UUID]:
        return [self.world.fellowship_id]

    async def lock_end_user(self, end_user_id: UUID) -> None: ...

    async def list_owned_fellowships(self, end_user_id: UUID):
        return []

    async def list_groups_awaiting_leader(self, end_user_id: UUID):
        return [GroupAwaitingLeader(fellowship_id=self.world.fellowship_id, fellowship_name="Northside", group_id=self.group_id, group_name="A")]

    async def count_contributions(self, end_user_id: UUID) -> ContributionCounts:
        return ContributionCounts()

    async def delete_personal_publications(self, end_user_id: UUID) -> None: ...

    async def delete_end_user(self, end_user_id: UUID) -> None:
        self.world.fellowships.memberships.pop((self.world.fellowship_id, end_user_id))

    async def is_platform_admin(self, auth_user_id: UUID) -> bool:
        return False

    async def delete_credential(self, auth_user_id: UUID) -> None: ...

    async def revoke_session_family(self, *, auth_user_id: UUID, family_id: UUID) -> None: ...


@dataclass(frozen=True)
class Push:
    to: str
    title: str
    body: str
    data: dict


class World(PrayerWorld):
    """Prayer/comment world whose services publish to an outbox, plus care, preferences, deletion, and Devices."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.outbox = Outbox()
        common = {"end_user_repository": self.end_users, "fellowship_repository": self.fellowships}
        self.service = FellowshipGroupService(
            **common, group_repository=self.groups, capacity_settings=self.capacity, clock=lambda: START, notifications=self.outbox
        )
        tokens = iter(f"invite-{index}" for index in range(1000))
        self.admissions = FellowshipAdmissionService(
            **common,
            admission_repository=self.admission,
            capacity_settings=self.capacity,
            clock=lambda: START,
            token_factory=lambda: next(tokens),
            notifications=self.outbox,
        )
        self.publication_service = FellowshipPublicationService(
            **common,
            group_repository=self.groups,
            publication_repository=self.publications,
            clock=lambda: START.replace(second=0, microsecond=next(self.ticks)),
            notifications=self.outbox,
        )
        from tests.routers.apis.v1.test_fellowship_care import StubCareRepository

        self.care = FellowshipCareService(
            **common, group_repository=self.groups, care_repository=StubCareRepository(self.fellowships), clock=lambda: START, notifications=self.outbox
        )
        self.preference_rows = ListingPreferences(self.fellowships)
        self.preferences = FellowshipNotificationPreferenceService(**common, group_repository=self.groups, preference_repository=self.preference_rows)
        self.devices = StubDeviceRepository()
        self.notifications = StubNotificationRepository()
        self.gateway = StubPushGateway()
        self.dispatcher = FellowshipNotificationDispatcher(
            fellowship_repository=self.fellowships,
            group_repository=self.groups,
            publication_repository=self.publications,
            preference_repository=self.preference_rows,
            push_service=PushService(self.devices, self.end_users, self.notifications, self.gateway),
        )
        self.phone_owner: dict[str, str] = {}

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        for module in (care_router_module, preferences_router_module, user_router_module):
            self.monkeypatch.setattr(module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    async def phone(self, person: EndUser, name: str, locale: str | None = "en") -> None:
        """Sign `person` in on one Device; its token names who received a push."""
        token = f"{name}-{locale}"
        self.phone_owner[token] = name
        await self.devices.upsert_device(
            device_key=token, token=token, platform="ios", app_version="1.0.0", locale=locale, end_user_id=person.id, last_used_at=START
        )

    async def phones(self, people: dict[str, EndUser]) -> None:
        for name, person in people.items():
            await self.phone(person, name)

    async def deliver(self) -> list[Push]:
        """What the middleware does after a successful commit: deliver every queued event, then report what reached a Device."""
        queued, self.outbox.queued = self.outbox.queued, []
        before = len(self.gateway.calls)
        for event in queued:
            await self.dispatcher.deliver(event)
        return [
            Push(to=self.phone_owner[token], title=call["title"], body=call["body"], data=call["data"])
            for call in self.gateway.calls[before:]
            for token in call["tokens"]
        ]

    async def apply(self, applicant: EndUser) -> str:
        token = await self.invite(self.owner, policy="approval")
        return (await self.join(applicant, token))["application"]["id"]

    async def decide(self, actor: EndUser, application_id: str, *, approve: bool) -> None:
        self.act_as(actor)
        handler = approve_application if approve else reject_application
        await handler(fellowship_id=self.fellowship_id, application_id=UUID(application_id), admission_service=self.admissions)

    async def dismiss(self, applicant: EndUser, application_id: str) -> None:
        self.act_as(applicant)
        await dismiss_application_result(application_id=UUID(application_id), admission_service=self.admissions)

    async def withdraw(self, applicant: EndUser, application_id: str) -> None:
        self.act_as(applicant)
        await withdraw_application(application_id=UUID(application_id), admission_service=self.admissions)

    async def current_state(self, person: EndUser, data: dict) -> tuple[str, str] | None:
        """What a tapped decision push resolves to, in the order docs/api/fellowship-notifications.md gives the App."""
        self.act_as(person)
        applications = (await list_my_applications(admission_service=self.admissions)).model_dump(mode="json", by_alias=True)["items"]
        fellowships = (await list_fellowships(fellowship_service=self.fellowship_service)).model_dump(mode="json", by_alias=True)["items"]
        if any(item["id"] == data["fellowshipId"] for item in fellowships):
            return "member", data["fellowshipId"]
        return next(((item["status"], item["id"]) for item in applications if item["fellowshipId"] == data["fellowshipId"]), None)

    async def request_care(self, actor: EndUser) -> None:
        self.act_as(actor)
        await submit_care_request(fellowship_id=self.fellowship_id, care_service=self.care)

    async def prefer(self, actor: EndUser, **body) -> None:
        self.act_as(actor)
        await update_notification_preferences(
            fellowship_id=self.fellowship_id, request=UpdateNotificationPreferencesRequest.model_validate(body), preference_service=self.preferences
        )

    async def delete_account(self, actor: EndUser, deletion: LeaderDeletion) -> None:
        self.act_as(actor)
        service = AccountDeletionService(
            end_user_repository=self.end_users, fellowship_repository=self.fellowships, deletion_repository=deletion, notifications=self.outbox
        )
        await delete_account(account_deletion_service=service)


async def setup(monkeypatch):
    """Owner, Admin, Group A (Lia leads, Mia), Group B (Lou leads, Max), Una unassigned; everyone has an English phone."""
    world = World(monkeypatch)
    admin, leader_a, member_a, leader_b, member_b, unassigned = two_groups(world)
    group_a = await world.grouped(leader_a, member_a, name="A")
    group_b = await world.grouped(leader_b, member_b, name="B")
    people = {
        "owner": world.owner,
        "admin": admin,
        "leader_a": leader_a,
        "member_a": member_a,
        "leader_b": leader_b,
        "member_b": member_b,
        "unassigned": unassigned,
    }
    await world.phones(people)
    await world.deliver()  # forget the setup's own Group and role pushes
    return world, people, group_a, group_b


def recipients(pushes: list[Push]) -> set[str]:
    return {push.to for push in pushes}


def base(world: World, notification_type: str, destination: str) -> dict:
    return {"type": notification_type, "fellowshipId": str(world.fellowship_id), "destination": destination}


# --- Applications ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_application_reaches_owners_and_admins_and_its_outcome_reaches_the_applicant(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    applicant = world.end_users.add()
    await world.phone(applicant, "applicant")

    application_id = await world.apply(applicant)
    pushes = await world.deliver()
    assert recipients(pushes) == {"owner", "admin"}
    assert all(push.data == base(world, "application.submitted", "applications") for push in pushes)

    await world.decide(people["admin"], application_id, approve=True)
    (push,) = await world.deliver()
    assert push == Push(to="applicant", title="Northside", body="Your application to join was approved.", data=base(world, "application.decided", "fellowship"))

    # A retried decision is refused, and the committed decision is not notified again.
    await expect_error(world.decide(people["admin"], application_id, approve=True), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    assert await world.deliver() == []


@pytest.mark.asyncio
async def test_a_declined_applicant_is_told_without_any_membership_or_preferences(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    applicant = world.end_users.add()
    await world.phone(applicant, "applicant", locale="zh-Hant")
    application_id = await world.apply(applicant)
    await world.prefer(people["owner"], categories={"applications": False})
    assert recipients(await world.deliver()) == {"admin"}

    await world.decide(world.owner, application_id, approve=False)

    (push,) = await world.deliver()
    assert (push.to, push.title, push.body) == ("applicant", "Northside", "你的加入申請未獲通過。")
    assert push.data == {**base(world, "application.decided", "my_applications"), "applicationId": application_id}

    await expect_error(world.decide(world.owner, application_id, approve=False), 409, FellowshipErrorCode.APPLICATION_NOT_PENDING)
    assert await world.deliver() == []


async def decided(monkeypatch, *, approve: bool, legacy: bool):
    """An applicant holding one decision push; `legacy` is the push sent before ROO-326, which named only the Fellowship."""
    world, _, _, _ = await setup(monkeypatch)
    applicant = world.end_users.add()
    await world.phone(applicant, "applicant")
    application_id = await world.apply(applicant)
    await world.deliver()
    await world.decide(world.owner, application_id, approve=approve)
    (push,) = await world.deliver()
    return world, applicant, application_id, base(world, "application.decided", "fellowship") if legacy else push.data


either_push = pytest.mark.parametrize("legacy", [False, True], ids=["current-push", "legacy-push"])


@either_push
@pytest.mark.asyncio
async def test_a_rejection_push_resolves_to_the_latest_state_through_reapplying_dismissing_and_joining(monkeypatch, legacy: bool) -> None:
    world, applicant, rejected_id, push = await decided(monkeypatch, approve=False, legacy=legacy)
    assert await world.current_state(applicant, push) == ("rejected", rejected_id)

    pending_id = await world.apply(applicant)
    assert pending_id != rejected_id
    assert await world.current_state(applicant, push) == ("pending", pending_id)

    await world.withdraw(applicant, pending_id)
    assert await world.current_state(applicant, push) is None  # the older rejection does not come back

    second_id = await world.apply(applicant)
    await world.decide(world.owner, second_id, approve=False)
    assert await world.current_state(applicant, push) == ("rejected", second_id)
    await world.dismiss(applicant, second_id)
    assert await world.current_state(applicant, push) is None

    await world.decide(world.owner, await world.apply(applicant), approve=True)
    assert await world.current_state(applicant, push) == ("member", str(world.fellowship_id))
    await world.leave(applicant)
    assert await world.current_state(applicant, push) is None


@either_push
@pytest.mark.asyncio
async def test_a_dismissed_rejection_stays_dismissed_when_its_push_is_opened(monkeypatch, legacy: bool) -> None:
    world, applicant, rejected_id, push = await decided(monkeypatch, approve=False, legacy=legacy)
    assert await world.current_state(applicant, push) == ("rejected", rejected_id)

    await world.dismiss(applicant, rejected_id)

    assert await world.current_state(applicant, push) is None
    assert await world.deliver() == []  # dismissing tells nobody


@either_push
@pytest.mark.asyncio
async def test_an_approval_push_grants_nothing_once_the_membership_ended(monkeypatch, legacy: bool) -> None:
    world, applicant, _, push = await decided(monkeypatch, approve=True, legacy=legacy)
    assert await world.current_state(applicant, push) == ("member", str(world.fellowship_id))

    await world.leave(applicant)
    assert await world.current_state(applicant, push) is None

    reapplied_id = await world.apply(applicant)
    assert await world.current_state(applicant, push) == ("pending", reapplied_id)

    await world.decide(world.owner, reapplied_id, approve=True)
    await world.remove(world.owner, applicant)
    assert await world.current_state(applicant, push) is None


@either_push
@pytest.mark.asyncio
async def test_a_rejection_push_opens_the_fellowship_after_a_direct_admission(monkeypatch, legacy: bool) -> None:
    world, applicant, _, push = await decided(monkeypatch, approve=False, legacy=legacy)

    await world.join(applicant, await world.invite(world.owner, policy="direct"))

    assert await world.current_state(applicant, push) == ("member", str(world.fellowship_id))


@either_push
@pytest.mark.parametrize("approve", [True, False], ids=["approved", "rejected"])
@pytest.mark.asyncio
async def test_a_decision_push_resolves_to_nothing_for_anyone_else_or_after_the_fellowship_is_dissolved(monkeypatch, approve: bool, legacy: bool) -> None:
    world, applicant, _, push = await decided(monkeypatch, approve=approve, legacy=legacy)
    stranger = world.end_users.add()

    assert await world.current_state(stranger, push) is None

    await world.dissolve(world.owner)
    assert await world.current_state(applicant, push) is None


# --- Group and role changes ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_group_and_role_changes_reach_only_the_member_they_change(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)

    await world.change_role(world.owner, people["member_a"], "group_leader")
    assert [(push.to, push.data) for push in await world.deliver()] == [("member_a", base(world, "member.role_changed", "fellowship"))]

    await world.change_role(world.owner, people["member_a"], "group_leader")  # unchanged: nothing new happened
    assert await world.deliver() == []

    await world.assign(people["admin"], group_b, people["unassigned"])
    await world.move(world.owner, people["member_b"], group_a)
    pushes = await world.deliver()
    assert [(push.to, push.data["type"]) for push in pushes] == [("unassigned", "member.group_changed"), ("member_b", "member.group_changed")]
    assert {push.body for push in pushes} == {"Your Group has changed."}


@pytest.mark.asyncio
async def test_archiving_a_group_tells_everyone_it_released_except_the_manager_who_archived_it(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    await world.assign(world.owner, group_a, people["admin"])
    await world.deliver()

    await world.archive_group(people["admin"], group_a)

    assert recipients(await world.deliver()) == {"leader_a", "member_a"}


# --- Preferences -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_each_members_category_switch_and_fellowship_pause_gate_their_own_push(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    await world.prefer(people["member_a"], categories={"announcements": False})
    await world.prefer(people["member_b"], paused=True)
    await world.prefer(people["leader_b"], categories={"comments": False})

    await world.publish(people["admin"], kind="announcement", title="Retreat", body="Sign up by Friday")

    assert recipients(await world.deliver()) == {"owner", "leader_a", "leader_b", "unassigned"}


@pytest.mark.asyncio
async def test_a_stepped_down_leader_stops_receiving_care_requests_even_with_the_switch_on(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    await world.assign(world.owner, group_a, people["admin"])  # the Admin also leads Group A
    await world.change_role(world.owner, people["leader_a"], "member")
    await world.deliver()

    await world.request_care(people["member_a"])

    assert recipients(await world.deliver()) == {"admin"}


# --- Announcements, activities, and Gatherings -----------------------------------------------


@pytest.mark.asyncio
async def test_announcements_reach_their_audience_and_ordinary_posts_and_shares_never_push(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)

    published = await world.publish(people["leader_a"], kind="announcement", body="Bring a friend", groups=[group_a])
    pushes = await world.deliver()
    assert recipients(pushes) == {"member_a"}  # Owners/Admins outside Group A are not its audience
    assert pushes[0].data == {**base(world, "announcement.published", "publication"), "publicationId": published["id"]}
    assert {push.title for push in pushes} == {"Northside"}
    assert all("Bring a friend" not in push.body for push in pushes)

    await world.publish(people["member_a"], kind="post", body="Hello all")
    await world.publish(people["member_a"], kind="share", body="Today's lesson")
    await world.publish(people["admin"], kind="gathering", title="Weekly", gathering=weekly(destination=CHURCH))
    assert await world.deliver() == []


@pytest.mark.asyncio
async def test_activities_and_their_schedule_changes_reach_the_audience_once(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    activity = await world.publish(people["admin"], kind="gathering", title="Christmas", gathering=dated(destination=CHURCH))
    pushes = await world.deliver()
    assert recipients(pushes) == {"owner", "leader_a", "member_a", "leader_b", "member_b", "unassigned"}
    assert pushes[0].data == {**base(world, "gathering.published", "gathering"), "publicationId": activity["id"]}

    await world.edit(people["admin"], activity["id"], title="Christmas", body="Edited text only", gathering=dated(destination=CHURCH))
    assert await world.deliver() == []

    await world.edit(people["admin"], activity["id"], title="Christmas", gathering=dated(destination=CHURCH, start_time="18:00"))
    pushes = await world.deliver()
    assert {push.data["type"] for push in pushes} == {"gathering.schedule_changed"}
    assert len(pushes) == 6


@pytest.mark.asyncio
async def test_regular_gathering_cancellations_name_the_occurrence_and_a_retry_sends_nothing(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    gathering = await world.publish(people["leader_a"], kind="gathering", title="Friday", groups=[group_a], gathering=weekly(destination=CHURCH))
    assert await world.deliver() == []

    await apply_occurrence(world, people["leader_a"], gathering["id"], original_date="2026-12-04", action="cancel")
    pushes = await world.deliver()
    assert recipients(pushes) == {"member_a"}
    assert pushes[0].data == {**base(world, "gathering.cancelled", "gathering"), "publicationId": gathering["id"], "occurrenceDate": "2026-12-04"}
    assert pushes[0].body == "A gathering has been cancelled."

    await apply_occurrence(world, people["leader_a"], gathering["id"], original_date="2026-12-04", action="cancel")
    assert await world.deliver() == []

    await apply_rule(
        world,
        people["leader_a"],
        gathering["id"],
        effective_from="2027-01-02",
        time_zone="Asia/Taipei",
        weekday="saturday",
        start_time="19:30",
        format="in_person",
        destination=CHURCH,
    )
    pushes = await world.deliver()
    assert {push.data["type"] for push in pushes} == {"gathering.schedule_changed"}
    assert "occurrenceDate" not in pushes[0].data


# --- Comments and prayer ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_comments_and_prayer_reach_only_the_author_and_each_has_its_own_switch(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", body="Job interview", groups=[group_a])
    assert await world.deliver() == []

    await world.pray(people["leader_a"], request["id"])
    await world.pray(people["leader_a"], request["id"])  # a repeat counts nothing new and sends nothing new
    await world.comment(people["member_a"], request["id"])  # nobody hears about their own comment
    (push,) = await world.deliver()
    assert (push.to, push.body, push.data) == (
        "member_a",
        "Someone prayed for your prayer request.",
        {**base(world, "prayer.received", "publication"), "publicationId": request["id"]},
    )

    await world.prefer(people["member_a"], categories={"prayers": False})
    await world.pray(world.owner, request["id"])
    await world.comment(world.owner, request["id"])
    assert [(push.to, push.data["type"]) for push in await world.deliver()] == [("member_a", "comment.created")]


# --- Care ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_care_requests_go_to_the_group_leaders_with_generic_copy_and_no_requester_in_the_payload(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    await world.phone(people["leader_a"], "leader_a", locale="zh-Hant")

    await world.request_care(people["member_a"])
    await world.request_care(people["member_a"])  # the retry returns the open request and notifies nobody again

    pushes = await world.deliver()
    assert sorted((push.title, push.body) for push in pushes) == [
        ("Care request", "Someone has asked for care. Open the App to follow up."),
        ("關懷請求", "有人需要關懷，請開啟 App 查看。"),
    ]
    assert recipients(pushes) == {"leader_a"}
    assert {tuple(sorted(push.data.items())) for push in pushes} == {tuple(sorted(base(world, "care.requested", "care_records").items()))}


@pytest.mark.asyncio
async def test_an_unassigned_members_care_request_falls_back_to_owners_and_admins(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)

    await world.request_care(people["unassigned"])

    assert recipients(await world.deliver()) == {"owner", "admin"}


# --- Account deletion ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_last_leaders_account_deletion_asks_owners_and_admins_for_a_replacement(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)

    await world.delete_account(people["leader_a"], LeaderDeletion(world, group_a))

    pushes = await world.deliver()
    assert recipients(pushes) == {"owner", "admin"}
    assert pushes[0].data == {**base(world, "group.awaiting_leader", "group"), "groupId": group_a}


@pytest.mark.asyncio
async def test_no_awaiting_leader_push_once_a_replacement_was_appointed_before_delivery(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    await world.delete_account(people["leader_a"], LeaderDeletion(world, group_a))
    queued = world.outbox.queued
    world.outbox.queued = []

    await world.change_role(world.owner, people["member_a"], "group_leader")
    world.outbox.queued = queued

    assert await world.deliver() == []


# --- Current state at delivery ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_people_who_left_or_were_removed_before_delivery_receive_nothing(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    await world.publish(people["admin"], kind="announcement", body="Picnic")
    pending = world.outbox.queued
    world.outbox.queued = []

    await world.remove(world.owner, people["member_b"])
    await world.leave(people["unassigned"])
    world.outbox.queued = pending

    assert recipients(await world.deliver()) == {"owner", "leader_a", "member_a", "leader_b"}


@pytest.mark.asyncio
async def test_hidden_content_is_not_announced_after_all(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    published = await world.publish(people["admin"], kind="announcement", body="Picnic")
    pending = world.outbox.queued
    world.outbox.queued = []

    await world.hide(world.owner, published["id"])
    world.outbox.queued = pending

    assert await world.deliver() == []


# --- Localization and gateway failure --------------------------------------------------------


@pytest.mark.asyncio
async def test_each_device_gets_copy_in_its_own_language(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    await world.phone(people["member_a"], "member_a", locale="zh-Hans")
    await world.phone(people["member_a"], "member_a", locale="fr")

    await world.change_role(world.owner, people["member_a"], "group_leader")

    assert sorted(push.body for push in await world.deliver()) == ["Your role has changed.", "Your role has changed.", "你的角色已变更。"]


@pytest.mark.asyncio
async def test_a_gateway_failure_is_recorded_and_never_fails_or_repeats_the_change(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    world.gateway._raise_error = RuntimeError("FCM unavailable")
    sent_before, deliveries_before = len(world.notifications.notifications), len(world.notifications.recorded_deliveries)

    await world.request_care(people["unassigned"])
    await world.deliver()

    assert [notification.category for notification in world.notifications.notifications[sent_before:]] == ["care.requested", "care.requested"]
    assert {delivery.status for delivery in world.notifications.recorded_deliveries[deliveries_before:]} == {DeliveryStatus.FAILED}

    world.gateway._raise_error = None
    await world.request_care(people["unassigned"])  # the App retries after a timeout: still one open request, nothing new
    assert await world.deliver() == []
    assert len(world.notifications.notifications) == sent_before + 2
    assert world.membership_of(people["unassigned"]).role == FellowshipRole.MEMBER
