"""HTTP seam for Posts, Shares, and Announcements with explicit audiences (ROO-131).

Runs the real publication, Group, departure, and Fellowship services over shared in-memory persistence,
so a transfer, archive, or departure made through one route is what the next publication read sees.
"""

from datetime import date
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import (
    PUBLIC_PUBLICATION_KINDS,
    AudienceScope,
    CommentStatus,
    FellowshipErrorCode,
    FellowshipRole,
    PublicationKind,
    PublicationStatus,
    PublicationVisibility,
    RsvpAnswer,
)
from portal.domain.fellowship.entities import (
    Gathering,
    GatheringOccurrenceException,
    GatheringRuleVersion,
    Publication,
    PublicationComment,
    PublicationReader,
    RsvpCounts,
)
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import fellowship_publications as publications_router_module
from portal.routers.apis.v1.fellowship_publications import (
    edit_publication,
    get_audience_options,
    get_publication,
    hide_publication,
    list_publications,
    pin_publication,
    publish,
    unpin_publication,
    withdraw_publication,
)
from portal.serializers.apis.v1.fellowship_publications import AudienceRequest, EditPublicationRequest, GatheringRequest, PublishRequest
from tests.routers.apis.v1.test_fellowship_groups import START, expect_error
from tests.routers.apis.v1.test_fellowship_lifecycle import World as LifecycleWorld


class StubPublications:
    """In-memory publications; `list_readable` mirrors the SQL filter rather than calling the domain rule.

    Prayer is a set of (publication, End user) pairs, like the database's unique pair, so a repeat cannot add a row.
    RSVPs are keyed by the same pair, so a new answer replaces the old one; they count only under a still-active membership.
    """

    def __init__(self, groups):
        self.groups = groups
        self.rows: dict[UUID, Publication] = {}
        self.prayers: set[tuple[UUID, UUID]] = set()
        self.comments: dict[UUID, PublicationComment] = {}
        self.rsvps: dict[tuple[UUID, UUID], tuple[UUID, RsvpAnswer]] = {}
        self.rule_versions: dict[UUID, list[GatheringRuleVersion]] = {}
        self.occurrence_exceptions: dict[UUID, dict[date, GatheringOccurrenceException]] = {}

    async def insert_publication(self, publication: Publication) -> None:
        self.rows[publication.id] = publication

    def _rsvp_counts(self, publication: Publication):
        if not publication.is_one_time_gathering:
            return None
        active = {membership.id for membership in self.groups.fellowships.memberships.values()}
        answers = [
            answer for (publication_id, _), (membership_id, answer) in self.rsvps.items() if publication_id == publication.id and membership_id in active
        ]
        return RsvpCounts(**{answer.value: answers.count(answer) for answer in RsvpAnswer})

    def _with_author(self, publication: Publication) -> Publication:
        return publication.model_copy(
            update={
                "author_display_name": self.groups.display_names.get(publication.author_user_id),
                "prayer_count": sum(1 for publication_id, _ in self.prayers if publication_id == publication.id),
                "comment_count": sum(1 for item in self.comments.values() if item.publication_id == publication.id and item.status == CommentStatus.ACTIVE),
                "rsvp_counts": self._rsvp_counts(publication),
            }
        )

    async def get_publication(self, *, fellowship_id: UUID, publication_id: UUID):
        publication = self.rows.get(publication_id)
        return None if publication is None or publication.fellowship_id != fellowship_id else self._with_author(publication)

    async def list_readable(
        self,
        *,
        reader: PublicationReader,
        kind,
        pinned,
        page: int,
        page_size: int,
        gathering_schedule=None,
        audience_scope=None,
        audience_group_id=None,
        own: bool = False,
    ):
        if audience_group_id is not None and not reader.reads_everything and audience_group_id not in reader.group_ids and not own:
            return [], 0

        def visible(item: Publication) -> bool:
            if item.fellowship_id != reader.fellowship_id or item.status == PublicationStatus.WITHDRAWN:
                return False
            if reader.reads_everything or item.author_membership_id == reader.membership_id:
                return True
            in_audience = item.audience_scope == AudienceScope.FELLOWSHIP or bool(set(item.audience_group_ids) & set(reader.group_ids))
            return item.status == PublicationStatus.ACTIVE and in_audience

        items = [item for item in self.rows.values() if visible(item)]
        items = [item for item in items if kind is None or item.kind == kind]
        items = [item for item in items if pinned is None or (item.pinned_at is not None) == pinned]
        items = [item for item in items if gathering_schedule is None or (item.gathering is not None and item.gathering.schedule == gathering_schedule)]
        items = [item for item in items if audience_scope is None or item.audience_scope == audience_scope]
        items = [item for item in items if audience_group_id is None or audience_group_id in item.audience_group_ids]
        items = [item for item in items if not own or item.author_membership_id == reader.membership_id]
        items.sort(key=lambda item: (item.pinned_at is None, -(item.pinned_at or START).timestamp(), -item.created_at.timestamp()))
        return [self._with_author(item) for item in items[page * page_size : (page + 1) * page_size]], len(items)

    async def list_readable_gatherings(
        self, *, reader: PublicationReader, pinned, gathering_schedule=None, audience_scope=None, audience_group_id=None, own: bool = False
    ) -> list[Publication]:
        items, _ = await self.list_readable(
            reader=reader,
            kind=PublicationKind.GATHERING,
            pinned=pinned,
            page=0,
            page_size=max(len(self.rows), 1),
            gathering_schedule=gathering_schedule,
            audience_scope=audience_scope,
            audience_group_id=audience_group_id,
            own=own,
        )
        return items

    async def list_public(self, *, fellowship_id: UUID, kind, gathering_schedule, page: int, page_size: int):
        """Mirrors the public-read SQL: active, public, Fellowship-wide, publicly publishable kinds only."""
        items = [
            item
            for item in self.rows.values()
            if item.fellowship_id == fellowship_id
            and item.visibility == PublicationVisibility.PUBLIC
            and item.status == PublicationStatus.ACTIVE
            and item.audience_scope == AudienceScope.FELLOWSHIP
            and item.kind in PUBLIC_PUBLICATION_KINDS
        ]
        items = [item for item in items if kind is None or item.kind == kind]
        items = [item for item in items if gathering_schedule is None or (item.gathering is not None and item.gathering.schedule == gathering_schedule)]
        items.sort(key=lambda item: (item.pinned_at is None, -(item.pinned_at or START).timestamp(), -item.created_at.timestamp()))
        return [self._with_author(item) for item in items[page * page_size : (page + 1) * page_size]], len(items)

    async def update_content(self, *, publication_id: UUID, title, body: str, lesson_date, edited_at) -> None:
        self.rows[publication_id] = self.rows[publication_id].model_copy(
            update={"title": title, "body": body, "lesson_date": lesson_date, "edited_at": edited_at}
        )

    async def set_status(self, *, publication_id: UUID, status: PublicationStatus, changed_at, changed_by_user_id) -> None:
        self.rows[publication_id] = self.rows[publication_id].model_copy(update={"status": status, "pinned_at": None})

    async def set_pinned(self, *, publication_id: UUID, pinned_at, pinned_by_user_id) -> None:
        self.rows[publication_id] = self.rows[publication_id].model_copy(update={"pinned_at": pinned_at})

    async def set_prayer_outcome(self, *, publication_id: UUID, outcome, answered_at, answer_note) -> None:
        self.rows[publication_id] = self.rows[publication_id].model_copy(
            update={"prayer_outcome": outcome, "answered_at": answered_at, "answer_note": answer_note}
        )

    async def update_gathering(self, *, publication_id: UUID, gathering: Gathering) -> None:
        assert self.rows[publication_id].kind == PublicationKind.GATHERING
        self.rows[publication_id] = self.rows[publication_id].model_copy(update={"gathering": gathering})

    async def list_rule_versions(self, publication_id: UUID) -> list[GatheringRuleVersion]:
        return sorted(self.rule_versions.get(publication_id, []), key=lambda item: item.effective_from)

    async def list_rule_versions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringRuleVersion]]:
        return {pid: await self.list_rule_versions(pid) for pid in publication_ids if pid in self.rule_versions}

    async def list_occurrence_exceptions(self, publication_id: UUID) -> list[GatheringOccurrenceException]:
        return [self.occurrence_exceptions[publication_id][key] for key in sorted(self.occurrence_exceptions.get(publication_id, {}))]

    async def list_occurrence_exceptions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringOccurrenceException]]:
        return {pid: await self.list_occurrence_exceptions(pid) for pid in publication_ids if pid in self.occurrence_exceptions}

    async def insert_rule_version(self, *, publication_id: UUID, fellowship_id: UUID, version: GatheringRuleVersion) -> None:
        self.rule_versions.setdefault(publication_id, []).append(version)

    async def upsert_occurrence_exception(self, *, publication_id: UUID, fellowship_id: UUID, exception: GatheringOccurrenceException) -> None:
        self.occurrence_exceptions.setdefault(publication_id, {})[exception.original_date] = exception

    async def delete_occurrence_exception(self, *, publication_id: UUID, original_date: date) -> None:
        self.occurrence_exceptions.get(publication_id, {}).pop(original_date, None)

    async def set_rsvp(self, *, publication_id: UUID, user_id: UUID, membership_id: UUID, answer: RsvpAnswer, answered_at) -> None:
        self.rsvps[(publication_id, user_id)] = (membership_id, answer)

    async def rsvp_answers(self, *, membership_id: UUID, publication_ids: list[UUID]) -> dict[UUID, RsvpAnswer]:
        return {
            publication_id: answer
            for (publication_id, _), (answered_under, answer) in self.rsvps.items()
            if answered_under == membership_id and publication_id in publication_ids
        }

    async def add_prayer(self, *, publication_id: UUID, user_id: UUID) -> None:
        self.prayers.add((publication_id, user_id))

    async def prayed_publication_ids(self, *, user_id: UUID, publication_ids: list[UUID]) -> set[UUID]:
        return {publication_id for publication_id, person in self.prayers if person == user_id and publication_id in publication_ids}

    async def insert_comment(self, comment: PublicationComment) -> None:
        self.comments[comment.id] = comment

    def _comment_with_author(self, comment: PublicationComment) -> PublicationComment:
        return comment.model_copy(update={"author_display_name": self.groups.display_names.get(comment.author_user_id)})

    async def get_comment(self, *, fellowship_id: UUID, publication_id: UUID, comment_id: UUID):
        comment = self.comments.get(comment_id)
        if comment is None or comment.fellowship_id != fellowship_id or comment.publication_id != publication_id:
            return None
        return self._comment_with_author(comment)

    async def list_comments(self, *, publication_id: UUID, page: int, page_size: int):
        items = sorted(
            (item for item in self.comments.values() if item.publication_id == publication_id and item.status == CommentStatus.ACTIVE),
            key=lambda item: item.created_at,
        )
        return [self._comment_with_author(item) for item in items[page * page_size : (page + 1) * page_size]], len(items)

    async def withdraw_comment(self, *, comment_id: UUID, withdrawn_at) -> None:
        self.comments[comment_id] = self.comments[comment_id].model_copy(update={"status": CommentStatus.WITHDRAWN})


class World(LifecycleWorld):
    """Lifecycle world plus publication routes over the same memberships and Groups."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.publications = StubPublications(self.groups)
        self.ticks = iter(range(10_000))
        self.publication_service = FellowshipPublicationService(
            end_user_repository=self.end_users,
            fellowship_repository=self.fellowships,
            group_repository=self.groups,
            publication_repository=self.publications,
            clock=lambda: START.replace(second=0, microsecond=next(self.ticks)),
            map_link_destinations_enabled=True,
        )

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        self.monkeypatch.setattr(publications_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    async def publish(
        self,
        actor: EndUser,
        *,
        kind="post",
        body="Hello",
        groups=(),
        scope=None,
        title=None,
        lesson_date=None,
        gathering: dict | None = None,
        fellowship_id: UUID | None = None,
        visibility: str | None = None,
    ) -> dict:
        self.act_as(actor)
        audience = AudienceRequest(scope=scope or ("groups" if groups else "fellowship"), group_ids=[UUID(str(group)) for group in groups])
        request = PublishRequest(
            kind=kind,
            title=title,
            body=body,
            lesson_date=lesson_date,
            audience=audience,
            gathering=None if gathering is None else GatheringRequest.model_validate(gathering),
            **({} if visibility is None else {"visibility": visibility}),
        )
        response = await publish(fellowship_id=fellowship_id or self.fellowship_id, request=request, publication_service=self.publication_service)
        return response.model_dump(mode="json", by_alias=True)

    async def read(self, actor: EndUser, publication_id: str) -> dict:
        self.act_as(actor)
        response = await get_publication(fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service)
        return response.model_dump(mode="json", by_alias=True)

    async def feed(
        self, actor: EndUser, *, kind=None, pinned=None, gathering_schedule=None, scope=None, group_id=None, own=None, order=None, page=0, page_size=20
    ) -> dict:
        self.act_as(actor)
        response = await list_publications(
            fellowship_id=self.fellowship_id,
            kind=kind,
            pinned=pinned,
            gathering_schedule=gathering_schedule,
            scope=scope,
            group_id=None if group_id is None else UUID(str(group_id)),
            own=own,
            order=order,
            page=page,
            page_size=page_size,
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def feed_ids(self, actor: EndUser, **filters) -> list[str]:
        return [item["id"] for item in (await self.feed(actor, **filters))["items"]]

    async def edit(self, actor: EndUser, publication_id: str, *, body="Edited", title=None, lesson_date=None, gathering: dict | None = None) -> dict:
        self.act_as(actor)
        response = await edit_publication(
            fellowship_id=self.fellowship_id,
            publication_id=UUID(publication_id),
            request=EditPublicationRequest(
                title=title, body=body, lesson_date=lesson_date, gathering=None if gathering is None else GatheringRequest.model_validate(gathering)
            ),
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def withdraw(self, actor: EndUser, publication_id: str) -> None:
        self.act_as(actor)
        await withdraw_publication(fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service)

    async def hide(self, actor: EndUser, publication_id: str) -> None:
        self.act_as(actor)
        await hide_publication(fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service)

    async def pin(self, actor: EndUser, publication_id: str, *, pinned: bool = True) -> dict:
        self.act_as(actor)
        handler = pin_publication if pinned else unpin_publication
        response = await handler(fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service)
        return response.model_dump(mode="json", by_alias=True)

    async def options(self, actor: EndUser, kind: str) -> dict:
        self.act_as(actor)
        response = await get_audience_options(fellowship_id=self.fellowship_id, kind=kind, publication_service=self.publication_service)
        return response.model_dump(mode="json", by_alias=True)

    async def readers(self, publication_id: str, people: dict[str, EndUser]) -> set[str]:
        """Everyone in `people` whose detail read and list both include the publication; the two must agree."""
        found = set()
        for name, person in people.items():
            listed = publication_id in await self.feed_ids(person)
            try:
                await self.read(person, publication_id)
                readable = True
            except Exception:  # noqa: BLE001 - any refusal means not readable
                readable = False
            assert listed == readable, f"{name}: list={listed} detail={readable}"
            if readable:
                found.add(name)
        return found


def two_groups(world: World):
    """Owner, Admin, Group A (leader + member), Group B (leader + member), and one Unassigned Member."""
    admin = world.member_with_role(FellowshipRole.ADMIN, name="Ada")
    leader_a, member_a = world.member_with_role(FellowshipRole.MEMBER, name="Lia"), world.member_with_role(FellowshipRole.MEMBER, name="Mia")
    leader_b, member_b = world.member_with_role(FellowshipRole.MEMBER, name="Lou"), world.member_with_role(FellowshipRole.MEMBER, name="Max")
    unassigned = world.member_with_role(FellowshipRole.MEMBER, name="Una")
    return admin, leader_a, member_a, leader_b, member_b, unassigned


async def setup(monkeypatch, world_class=None):
    world = (world_class or World)(monkeypatch)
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
    return world, people, group_a, group_b


EVERYONE = {"owner", "admin", "leader_a", "member_a", "leader_b", "member_b", "unassigned"}


# --- Publishing and audiences -------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_publishes_a_fellowship_wide_post_with_a_camel_case_contract(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)

    payload = await world.publish(people["member_a"], kind="post", title="  Picnic  ", body="  See you Saturday  ")

    assert "data" not in payload
    assert payload["kind"] == "post" and payload["status"] == "active"
    assert (payload["title"], payload["body"]) == ("Picnic", "See you Saturday")
    assert payload["audience"] == {"scope": "fellowship", "groups": [], "visibleToManagers": True}
    assert payload["author"] == {"userId": str(people["member_a"].id), "displayName": "Mia"}
    assert payload["viewer"] == {
        "canEdit": True,
        "canWithdraw": True,
        "canHide": False,
        "canReport": False,
        "canPin": False,
        "canComment": True,
        "canPray": False,
        "hasPrayed": False,
        "canUpdatePrayerOutcome": False,
        "canRsvp": False,
    }
    assert (payload["prayer"], payload["commentCount"]) == (None, 0)
    assert payload["isPinned"] is False and payload["lessonDate"] is None and payload["editedAt"] is None
    assert await world.readers(payload["id"], people) == EVERYONE


@pytest.mark.asyncio
async def test_a_scoped_directory_does_not_narrow_fellowship_wide_audiences(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    # ROO-190: member_b and the Unassigned member cannot see member_a in the directory ...
    assert str(people["member_a"].id) not in {item["userId"] for item in (await world.members(people["member_b"]))["items"]}
    assert (await world.members(people["unassigned"]))["items"] == []
    await expect_error(world.group(people["member_b"], group_a), 403, FellowshipErrorCode.PERMISSION_DENIED)

    payload = await world.publish(people["member_a"], kind="post", title="Picnic", body="See you Saturday")

    # ... yet everyone still reads what member_a publishes to the whole Fellowship.
    assert await world.readers(payload["id"], people) == EVERYONE
    unassigned_post = await world.publish(people["unassigned"], kind="post", title="Hello", body="New here")
    assert await world.readers(unassigned_post["id"], people) == EVERYONE


@pytest.mark.asyncio
async def test_group_audience_reaches_its_current_members_and_the_owners_and_admins_only(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)

    payload = await world.publish(people["member_a"], groups=[group_a])

    assert payload["audience"] == {"scope": "groups", "groups": [{"id": group_a, "name": "A", "status": "active"}], "visibleToManagers": True}
    assert await world.readers(payload["id"], people) == {"owner", "admin", "leader_a", "member_a"}


@pytest.mark.asyncio
async def test_owners_and_admins_address_several_groups_and_nobody_else_can(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    leader_c = world.member_with_role(FellowshipRole.MEMBER)
    group_c = await world.grouped(leader_c, name="C")

    payload = await world.publish(people["admin"], kind="announcement", groups=[group_a, group_b])

    assert {item["id"] for item in payload["audience"]["groups"]} == {group_a, group_b}
    assert await world.readers(payload["id"], {**people, "leader_c": leader_c}) == {"owner", "admin", "leader_a", "member_a", "leader_b", "member_b"}
    for person in ("leader_a", "member_a"):
        await expect_error(world.publish(people[person], groups=[group_a, group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["member_a"], groups=[group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["unassigned"], groups=[group_c]), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_audience_targets_must_be_groups_of_the_same_fellowship(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    other_fellowship = world.add_fellowship("Elsewhere")
    foreign_group = uuid4()
    world.groups.groups[foreign_group] = world.groups.groups[UUID(group_a)].model_copy(update={"id": foreign_group, "fellowship_id": other_fellowship})
    foreign_group = str(foreign_group)

    await expect_error(world.publish(world.owner, groups=[foreign_group]), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    await expect_error(world.publish(world.owner, groups=[group_a, foreign_group]), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    await expect_error(world.publish(world.owner, groups=[str(uuid4())]), 404, FellowshipErrorCode.GROUP_NOT_FOUND)
    await expect_error(world.publish(world.owner, scope="fellowship", groups=[group_a]), 400, FellowshipErrorCode.INVALID_AUDIENCE)
    await expect_error(world.publish(world.owner, scope="groups"), 400, FellowshipErrorCode.INVALID_AUDIENCE)
    await expect_error(world.publish(world.owner, groups=[group_a, group_a]), 400, FellowshipErrorCode.INVALID_AUDIENCE)
    await expect_error(world.publish(world.owner, scope="everyone"), 400, FellowshipErrorCode.INVALID_AUDIENCE)
    await expect_error(world.publish(world.owner, kind="event"), 400, FellowshipErrorCode.INVALID_PUBLICATION_KIND)
    await expect_error(world.publish(people["member_a"], fellowship_id=other_fellowship), 403, FellowshipErrorCode.NOT_MEMBER)
    assert world.publications.rows == {}


@pytest.mark.asyncio
async def test_announcements_belong_to_managers_and_to_group_leaders_for_their_own_group(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)

    own_group = await world.publish(people["leader_a"], kind="announcement", groups=[group_a])
    fellowship_wide = await world.publish(world.owner, kind="announcement")

    assert own_group["viewer"]["canPin"] is True
    assert await world.readers(own_group["id"], people) == {"owner", "admin", "leader_a", "member_a"}
    assert await world.readers(fellowship_wide["id"], people) == EVERYONE
    await expect_error(world.publish(people["leader_a"], kind="announcement"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["leader_a"], kind="announcement", groups=[group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["member_a"], kind="announcement", groups=[group_a]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["unassigned"], kind="announcement"), 403, FellowshipErrorCode.PERMISSION_DENIED)


@pytest.mark.asyncio
async def test_shares_link_optionally_to_a_daily_lesson_date_and_other_kinds_do_not(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)

    linked = await world.publish(people["member_a"], kind="share", groups=[group_a], lesson_date=date(2026, 11, 28))
    plain = await world.publish(people["member_a"], kind="share")

    assert (linked["lessonDate"], plain["lessonDate"]) == ("2026-11-28", None)
    await expect_error(world.publish(people["member_a"], kind="post", lesson_date=date(2026, 11, 28)), 400, FellowshipErrorCode.LESSON_DATE_NOT_ALLOWED)
    await expect_error(
        world.edit(people["member_a"], (await world.publish(world.owner))["id"], lesson_date=date(2026, 11, 28)), 403, FellowshipErrorCode.PERMISSION_DENIED
    )
    post = await world.publish(people["member_a"])
    await expect_error(world.edit(people["member_a"], post["id"], lesson_date=date(2026, 11, 28)), 400, FellowshipErrorCode.LESSON_DATE_NOT_ALLOWED)
    assert (await world.edit(people["member_a"], linked["id"], body="Updated", lesson_date=None))["lessonDate"] is None


@pytest.mark.asyncio
async def test_audience_options_offer_exactly_what_publishing_accepts(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    archived = await world.grouped(world.member_with_role(FellowshipRole.MEMBER), name="Old")
    await world.archive_group(world.owner, archived)

    member_post = await world.options(people["member_a"], "post")
    leader_announcement = await world.options(people["leader_a"], "announcement")
    owner_announcement = await world.options(world.owner, "announcement")
    unassigned_share = await world.options(people["unassigned"], "share")
    member_announcement = await world.options(people["member_a"], "announcement")

    assert member_post == {
        "kind": "post",
        "canPublish": True,
        "fellowshipWide": True,
        "groups": [{"id": group_a, "name": "A"}],
        "multipleGroups": False,
        "canPublishPublicly": False,
        "visibleToManagers": True,
    }
    assert (leader_announcement["fellowshipWide"], leader_announcement["groups"]) == (False, [{"id": group_a, "name": "A"}])
    assert (owner_announcement["fellowshipWide"], [item["id"] for item in owner_announcement["groups"]], owner_announcement["multipleGroups"]) == (
        True,
        [group_a, group_b],
        True,
    )
    assert (unassigned_share["canPublish"], unassigned_share["groups"]) == (True, [])
    assert (member_announcement["canPublish"], member_announcement["fellowshipWide"], member_announcement["groups"]) == (False, False, [])
    await expect_error(world.options(people["member_a"], "event"), 400, FellowshipErrorCode.INVALID_PUBLICATION_KIND)


# --- Editing, withdrawal, hiding ----------------------------------------------------------


@pytest.mark.asyncio
async def test_only_the_author_edits_text_and_the_audience_cannot_change(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    payload = await world.publish(people["member_a"], groups=[group_a], body="First")

    edited = await world.edit(people["member_a"], payload["id"], title="Now titled", body="Second")

    assert (edited["title"], edited["body"], edited["audience"]) == ("Now titled", "Second", payload["audience"])
    assert edited["editedAt"] is not None and edited["createdAt"] == payload["createdAt"]
    for person in ("owner", "admin", "leader_a"):
        await expect_error(world.edit(people[person], payload["id"], body="Rewritten"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.edit(people["member_b"], payload["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    with pytest.raises(ValidationError):
        EditPublicationRequest.model_validate({"body": "Wider", "audience": {"scope": "fellowship"}})
    assert (await world.read(world.owner, payload["id"]))["body"] == "Second"


@pytest.mark.asyncio
async def test_withdrawal_is_the_authors_and_removes_the_publication_for_everyone(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    payload = await world.publish(people["member_a"])

    for person in ("owner", "admin", "member_b"):
        await expect_error(world.withdraw(people[person], payload["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await world.withdraw(people["member_a"], payload["id"])
    await world.withdraw(people["member_a"], payload["id"])

    assert await world.readers(payload["id"], people) == set()
    await expect_error(world.read(world.owner, payload["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.edit(people["member_a"], payload["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.hide(world.owner, payload["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_managers_hide_without_rewriting_and_the_author_keeps_view_and_withdrawal(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    payload = await world.publish(people["member_a"], body="Original words")

    await expect_error(world.hide(people["member_b"], payload["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.hide(people["leader_a"], payload["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await world.hide(people["admin"], payload["id"])
    await world.hide(world.owner, payload["id"])

    assert await world.readers(payload["id"], people) == {"owner", "admin", "member_a"}
    as_author = await world.read(people["member_a"], payload["id"])
    assert (as_author["status"], as_author["body"]) == ("hidden", "Original words")
    assert as_author["viewer"] == {
        "canEdit": False,
        "canWithdraw": True,
        "canHide": False,
        "canReport": False,
        "canPin": False,
        "canComment": False,
        "canPray": False,
        "hasPrayed": False,
        "canUpdatePrayerOutcome": False,
        "canRsvp": False,
    }
    await expect_error(world.edit(people["member_a"], payload["id"]), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)
    await world.withdraw(people["member_a"], payload["id"])
    assert await world.readers(payload["id"], people) == set()


@pytest.mark.asyncio
async def test_group_leaders_hide_only_publications_addressed_solely_to_their_group(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    own_group = await world.publish(people["member_a"], groups=[group_a])
    shared = await world.publish(world.owner, groups=[group_a, group_b])
    other_group = await world.publish(people["member_b"], groups=[group_b])

    assert (await world.read(people["leader_a"], own_group["id"]))["viewer"]["canHide"] is True
    assert (await world.read(people["leader_a"], shared["id"]))["viewer"]["canHide"] is False
    await world.hide(people["leader_a"], own_group["id"])
    await world.hide(people["leader_a"], own_group["id"])
    await expect_error(world.hide(people["leader_a"], shared["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.hide(people["leader_a"], other_group["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)

    assert await world.readers(own_group["id"], people) == {"owner", "admin", "member_a"}


# --- Pinning ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pinned_announcements_come_first_within_the_pinners_scope(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    older = await world.publish(world.owner, kind="announcement", body="Older")
    group_notice = await world.publish(people["leader_a"], kind="announcement", groups=[group_a])
    post = await world.publish(people["member_a"])
    newer = await world.publish(world.owner, kind="announcement", body="Newer")

    await expect_error(world.pin(people["leader_a"], older["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.pin(people["member_a"], group_notice["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.pin(world.owner, post["id"]), 400, FellowshipErrorCode.PUBLICATION_NOT_PINNABLE)
    pinned = await world.pin(world.owner, older["id"])
    assert pinned["isPinned"] is True and pinned["pinnedAt"] is not None
    assert (await world.pin(people["leader_a"], group_notice["id"]))["isPinned"] is True

    assert await world.feed_ids(people["member_a"]) == [group_notice["id"], older["id"], newer["id"], post["id"]]
    assert await world.feed_ids(people["member_b"], kind="announcement") == [older["id"], newer["id"]]
    assert await world.feed_ids(people["member_a"], pinned=True) == [group_notice["id"], older["id"]]

    assert (await world.pin(world.owner, older["id"], pinned=False))["isPinned"] is False
    await world.hide(world.owner, group_notice["id"])
    assert await world.feed_ids(world.owner, pinned=True) == []
    await expect_error(world.pin(world.owner, group_notice["id"]), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)


@pytest.mark.asyncio
async def test_lists_paginate_with_the_shared_page_shape(monkeypatch) -> None:
    world, people, _, _ = await setup(monkeypatch)
    ids = [(await world.publish(people["member_a"], body=f"#{index}"))["id"] for index in range(5)]

    page = await world.feed(people["member_b"], page=1, page_size=2)

    assert {key: page[key] for key in ("page", "pageSize", "total", "totalPages")} == {"page": 1, "pageSize": 2, "total": 5, "totalPages": 3}
    assert [item["id"] for item in page["items"]] == list(reversed(ids))[2:4]
    await expect_error(world.feed(people["member_b"], kind="event"), 400, FellowshipErrorCode.INVALID_PUBLICATION_KIND)


# --- Scope, Group, and own filters (ROO-193) -----------------------------------------------


WEEKLY_GATHERING = {
    "schedule": "regular",
    "time_zone": "Asia/Taipei",
    "weekday": "friday",
    "start_time": "19:30",
    "format": "in_person",
    "destination": {"address": "1 Main St, Taipei"},
}


@pytest.mark.asyncio
async def test_scope_group_and_own_filters_apply_before_paging(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    fellowship_post = await world.publish(people["member_a"], body="wide")
    group_a_post = await world.publish(people["leader_a"], groups=[group_a], body="A")
    group_b_post = await world.publish(people["leader_b"], groups=[group_b], body="B")
    mine = await world.publish(people["member_a"], groups=[group_a], body="mine")
    prayer = await world.publish(people["member_a"], kind="prayer", groups=[group_a], body="pray")
    notice = await world.publish(people["leader_a"], kind="announcement", groups=[group_a], body="pin me")
    gathering = await world.publish(people["leader_a"], kind="gathering", groups=[group_a], title="Friday", body="meet", gathering=WEEKLY_GATHERING)
    await world.pin(people["leader_a"], notice["id"])

    assert await world.feed_ids(people["member_a"], scope="fellowship") == [fellowship_post["id"]]
    assert set(await world.feed_ids(people["member_a"], scope="groups")) == {group_a_post["id"], mine["id"], prayer["id"], notice["id"], gathering["id"]}
    assert set(await world.feed_ids(people["member_a"], group_id=group_a)) == {group_a_post["id"], mine["id"], prayer["id"], notice["id"], gathering["id"]}
    assert await world.feed_ids(people["member_a"], group_id=group_b) == []
    assert set(await world.feed_ids(people["member_a"], own=True)) == {fellowship_post["id"], mine["id"], prayer["id"]}
    assert await world.feed_ids(people["member_a"], own=True, kind="prayer") == [prayer["id"]]
    assert await world.feed_ids(people["member_a"], scope="groups", pinned=True) == [notice["id"]]
    assert await world.feed_ids(people["member_a"], group_id=group_a, gathering_schedule="regular") == [gathering["id"]]

    filtered = await world.feed(world.owner, scope="groups", page=1, page_size=1)
    assert filtered["total"] == 6 and filtered["totalPages"] == 6
    assert len(filtered["items"]) == 1
    assert group_b_post["id"] in await world.feed_ids(world.owner, group_id=group_b)

    await world.hide(world.owner, prayer["id"])
    await world.withdraw(people["member_a"], mine["id"])
    assert set(await world.feed_ids(people["member_a"], own=True)) == {fellowship_post["id"], prayer["id"]}
    hidden_own = (await world.feed(people["member_a"], own=True, kind="prayer"))["items"][0]
    assert hidden_own["status"] == "hidden"
    assert hidden_own["prayer"]["prayerCount"] is None
    assert hidden_own["commentCount"] is None

    await expect_error(world.feed(people["member_a"], scope="public"), 400, FellowshipErrorCode.INVALID_PUBLICATION_FILTER)
    await expect_error(world.feed(people["member_a"], scope="fellowship", group_id=group_a), 400, FellowshipErrorCode.INVALID_PUBLICATION_FILTER)
    await expect_error(world.feed(world.owner, group_id=uuid4()), 404, FellowshipErrorCode.GROUP_NOT_FOUND)


@pytest.mark.asyncio
async def test_own_and_group_filters_respect_transfer_and_rejoin(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    mine = await world.publish(people["member_a"], kind="prayer", groups=[group_a], body="old group")
    theirs = await world.publish(people["leader_a"], groups=[group_a], body="stays")
    await world.move(world.owner, people["member_a"], group_b)

    assert await world.feed_ids(people["member_a"], own=True) == [mine["id"]]
    own_item = (await world.feed(people["member_a"], own=True))["items"][0]
    assert own_item["commentCount"] is None
    assert own_item["prayer"]["prayerCount"] is None
    assert own_item["viewer"]["canWithdraw"] is True
    assert own_item["viewer"]["canComment"] is False
    assert await world.feed_ids(people["member_a"], group_id=group_a) == []
    assert theirs["id"] not in await world.feed_ids(people["member_a"], own=True)

    token = await world.invite(world.owner)
    await world.leave(people["member_a"])
    await world.join(people["member_a"], token)
    assert await world.feed_ids(people["member_a"], own=True) == []

    await world.archive_group(world.owner, group_a)
    assert theirs["id"] in await world.feed_ids(world.owner, group_id=group_a)


# --- Transfer, archive, departure ---------------------------------------------------------


@pytest.mark.asyncio
async def test_transfer_keeps_content_in_its_group_and_leaves_the_author_view_and_withdrawal_only(monkeypatch) -> None:
    world, people, group_a, group_b = await setup(monkeypatch)
    mine = await world.publish(people["member_a"], groups=[group_a])
    theirs = await world.publish(people["leader_a"], groups=[group_a])
    b_history = await world.publish(people["member_b"], groups=[group_b])

    await world.move(world.owner, people["member_a"], group_b)

    as_author = await world.read(people["member_a"], mine["id"])
    assert as_author["audience"]["groups"] == [{"id": group_a, "name": "A", "status": "active"}]
    assert as_author["viewer"] == {
        "canEdit": False,
        "canWithdraw": True,
        "canHide": False,
        "canReport": False,
        "canPin": False,
        "canComment": False,
        "canPray": False,
        "hasPrayed": False,
        "canUpdatePrayerOutcome": False,
        "canRsvp": False,
    }
    await expect_error(world.edit(people["member_a"], mine["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert await world.readers(theirs["id"], people) == {"owner", "admin", "leader_a"}
    assert "member_a" in await world.readers(b_history["id"], people)
    await world.withdraw(people["member_a"], mine["id"])
    assert await world.readers(mine["id"], people) == set()


@pytest.mark.asyncio
async def test_archived_group_history_is_read_only_for_managers_and_its_remaining_authors(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    mine = await world.publish(people["member_a"], groups=[group_a])
    theirs = await world.publish(people["leader_a"], groups=[group_a])
    notice = await world.publish(world.owner, kind="announcement", groups=[group_a])

    await world.archive_group(world.owner, group_a)

    assert await world.readers(theirs["id"], people) == {"owner", "admin", "leader_a"}
    as_author = await world.read(people["member_a"], mine["id"])
    assert as_author["audience"]["groups"][0]["status"] == "archived"
    assert as_author["viewer"]["canEdit"] is False
    await expect_error(world.edit(people["member_a"], mine["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.publish(world.owner, groups=[group_a]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.pin(world.owner, notice["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await world.withdraw(people["member_a"], mine["id"])
    await expect_error(world.read(world.owner, mine["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_leaving_or_removal_ends_every_publication_path_including_own_content(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    left = await world.publish(people["member_a"], groups=[group_a])
    removed = await world.publish(people["member_b"])

    await world.leave(people["member_a"])
    await world.remove(world.owner, people["member_b"])

    for person, publication in (("member_a", left), ("member_b", removed)):
        await expect_error(world.read(people[person], publication["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
        await expect_error(world.feed(people[person]), 403, FellowshipErrorCode.NOT_MEMBER)
        await expect_error(world.withdraw(people[person], publication["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
        await expect_error(world.edit(people[person], publication["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    assert (await world.read(world.owner, left["id"]))["author"]["userId"] == str(people["member_a"].id)
    remaining = {name: person for name, person in people.items() if name not in ("member_a", "member_b")}
    assert await world.readers(left["id"], remaining) == {"owner", "admin", "leader_a"}
    assert await world.readers(removed["id"], remaining) == set(remaining)


@pytest.mark.asyncio
async def test_rejoining_does_not_restore_rights_over_publications_written_before_leaving(monkeypatch) -> None:
    world, people, group_a, _ = await setup(monkeypatch)
    group_post = await world.publish(people["member_a"], groups=[group_a])
    wide_post = await world.publish(people["member_a"])
    hidden_post = await world.publish(people["member_a"])
    await world.hide(world.owner, hidden_post["id"])
    token = await world.invite(world.owner)

    await world.leave(people["member_a"])
    await world.join(people["member_a"], token)

    await expect_error(world.read(people["member_a"], group_post["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.read(people["member_a"], hidden_post["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    as_ordinary_reader = await world.read(people["member_a"], wide_post["id"])
    assert as_ordinary_reader["viewer"] == {
        "canEdit": False,
        "canWithdraw": False,
        "canHide": False,
        "canReport": True,
        "canPin": False,
        "canComment": True,
        "canPray": False,
        "hasPrayed": False,
        "canUpdatePrayerOutcome": False,
        "canRsvp": False,
    }
    await expect_error(world.edit(people["member_a"], wide_post["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.withdraw(people["member_a"], wide_post["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert set(await world.feed_ids(people["member_a"])) == {wide_post["id"]}
    fresh = await world.publish(people["member_a"])
    assert (await world.read(people["member_a"], fresh["id"]))["viewer"]["canEdit"] is True
