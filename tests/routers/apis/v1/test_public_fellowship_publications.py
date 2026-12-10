"""HTTP seam for public publishing and anonymous reduced reads (ROO-139).

Reuses the gathering world, so the real publication service decides both what a member may publish
publicly and what an anonymous reader receives. Public handlers run without any user context.
"""

from typing import Optional
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipDiscoverability, FellowshipErrorCode, FellowshipRole
from portal.exceptions.responses import ApiBaseException
from portal.routers.apis.v1 import fellowship_publications as publications_router_module
from portal.routers.apis.v1 import public_fellowship_publications as public_router_module
from portal.routers.apis.v1.fellowship_publications import (
    add_comment,
    edit_publication,
    hide_publication,
    list_comments,
    pin_publication,
    pray,
    rsvp,
    withdraw_publication,
)
from portal.routers.apis.v1.public_fellowship_publications import get_public_publication, list_public_gathering_occurrences, list_public_publications
from portal.serializers.apis.v1.fellowship_publications import AddCommentRequest, EditPublicationRequest, RsvpRequest
from tests.routers.apis.v1.test_fellowship_gathering_changes import apply_occurrence, freeze_occurrence_today, occurrences
from tests.routers.apis.v1.test_fellowship_gatherings import LINKED, LINKED_RESPONSE, MEET, dated, weekly
from tests.routers.apis.v1.test_fellowship_gatherings import World as GatheringWorld
from tests.routers.apis.v1.test_fellowship_groups import expect_error
from tests.routers.apis.v1.test_fellowship_publications import setup

PUBLIC_KEYS = {"id", "fellowship", "kind", "title", "body", "author", "isPinned", "createdAt", "editedAt", "gathering"}


class World(GatheringWorld):
    """Gathering world plus the anonymous public routes, called with no signed-in End user at all."""

    async def public_read(self, publication_id: str, *, fellowship_id: UUID | None = None) -> dict:
        response = await get_public_publication(
            fellowship_id=fellowship_id or self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def public_feed(self, *, kind=None, gathering_schedule=None, page=0, page_size=20, fellowship_id: UUID | None = None) -> dict:
        response = await list_public_publications(
            fellowship_id=fellowship_id or self.fellowship_id,
            kind=kind,
            gathering_schedule=gathering_schedule,
            page=page,
            page_size=page_size,
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def public_ids(self, **filters) -> list[str]:
        return [item["id"] for item in (await self.public_feed(**filters))["items"]]

    async def public_occurrence_page(self, publication_id: str, *, after: Optional[str] = None, limit: int = 10) -> dict:
        response = await list_public_gathering_occurrences(
            fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), after=after, limit=limit, publication_service=self.publication_service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def public_occurrences(self, publication_id: str, *, after: Optional[str] = None, limit: int = 50) -> list[dict]:
        return (await self.public_occurrence_page(publication_id, after=after, limit=limit))["items"]

    def outsider(self, name: str = "Otto") -> EndUser:
        """A signed-in End user who belongs to another Fellowship only."""
        return self.member_with_role(FellowshipRole.OWNER, name=name, fellowship_id=self.add_fellowship("Elsewhere"))


async def public_world(monkeypatch):
    return await setup(monkeypatch, World)


# --- Publishing publicly --------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_owners_and_admins_publish_fellowship_wide_posts_announcements_and_gatherings_publicly(monkeypatch, role) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    actor = people[role]

    post = await world.publish(actor, kind="post", body="Open picnic", visibility="public")
    announcement = await world.publish(actor, kind="announcement", body="Service moves to 10am", visibility="public")
    gathering = await world.gathering(actor, weekly(), visibility="public")
    internal = await world.publish(actor, kind="post", body="Members only")

    assert {post["visibility"], announcement["visibility"], gathering["visibility"]} == {"public"}
    assert internal["visibility"] == "internal"
    assert set(await world.public_ids()) == {post["id"], announcement["id"], gathering["id"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["prayer", "share"])
async def test_prayer_requests_and_shares_are_never_public_whoever_publishes(monkeypatch, kind) -> None:
    world, people, _, _ = await public_world(monkeypatch)

    await expect_error(
        world.publish(people["owner"], kind=kind, body="Please pray", visibility="public"), 400, FellowshipErrorCode.PUBLIC_PUBLICATION_NOT_ALLOWED
    )
    assert await world.public_ids() == []
    assert await world.feed_ids(people["owner"]) == []


@pytest.mark.asyncio
async def test_public_publishing_needs_a_fellowship_wide_audience_not_groups(monkeypatch) -> None:
    world, people, group_a, group_b = await public_world(monkeypatch)

    await expect_error(
        world.publish(people["owner"], kind="post", groups=[group_a], visibility="public"), 400, FellowshipErrorCode.PUBLIC_PUBLICATION_NOT_ALLOWED
    )
    await expect_error(
        world.publish(people["admin"], kind="announcement", groups=[group_a, group_b], visibility="public"),
        400,
        FellowshipErrorCode.PUBLIC_PUBLICATION_NOT_ALLOWED,
    )
    assert await world.feed_ids(people["owner"]) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["leader_a", "member_a", "unassigned"])
async def test_group_leaders_and_members_cannot_publish_publicly(monkeypatch, role) -> None:
    world, people, _, _ = await public_world(monkeypatch)

    await expect_error(world.publish(people[role], kind="post", visibility="public"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert await world.public_ids() == []


@pytest.mark.asyncio
async def test_unknown_visibility_is_refused(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)

    await expect_error(world.publish(people["owner"], kind="post", visibility="everyone"), 400, FellowshipErrorCode.INVALID_VISIBILITY)


@pytest.mark.asyncio
async def test_audience_options_say_whether_the_caller_may_publish_this_kind_publicly(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)

    assert (await world.options(people["owner"], "post"))["canPublishPublicly"] is True
    assert (await world.options(people["admin"], "gathering"))["canPublishPublicly"] is True
    assert (await world.options(people["owner"], "prayer"))["canPublishPublicly"] is False
    assert (await world.options(people["owner"], "share"))["canPublishPublicly"] is False
    assert (await world.options(people["leader_a"], "announcement"))["canPublishPublicly"] is False
    assert (await world.options(people["member_a"], "post"))["canPublishPublicly"] is False


@pytest.mark.asyncio
async def test_existing_publications_never_convert_to_public_a_wider_audience_needs_a_new_one(monkeypatch) -> None:
    world, people, group_a, _ = await public_world(monkeypatch)
    internal = await world.publish(people["owner"], kind="post", body="Fellowship only")
    restricted = await world.publish(people["owner"], kind="post", groups=[group_a], body="Group A only")

    for publication in (internal, restricted):
        with pytest.raises(ValidationError):
            EditPublicationRequest.model_validate({"body": "Now public", "visibility": "public"})
        edited = await world.edit(people["owner"], publication["id"], body="Edited")
        assert edited["visibility"] == "internal"
        await expect_error(world.public_read(publication["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)

    republished = await world.publish(people["owner"], kind="post", body="Now for everyone", visibility="public")
    assert await world.public_ids() == [republished["id"]]


# --- Fellowship discoverability -------------------------------------------------------------


@pytest.mark.asyncio
async def test_fellowship_discoverability_never_overrides_publication_visibility(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    fellowship = world.fellowships.fellowships[world.fellowship_id]
    public_post = await world.publish(people["owner"], kind="post", body="For everyone", visibility="public")
    internal_post = await world.publish(people["owner"], kind="post", body="Members only")

    # A private Fellowship still serves its explicitly public publication.
    assert fellowship.discoverability == FellowshipDiscoverability.PRIVATE
    assert await world.public_ids() == [public_post["id"]]
    assert (await world.public_read(public_post["id"]))["body"] == "For everyone"

    # A public Fellowship never exposes its internal publications.
    world.fellowships.fellowships[world.fellowship_id] = fellowship.model_copy(update={"discoverability": FellowshipDiscoverability.PUBLIC})
    assert await world.public_ids() == [public_post["id"]]
    await expect_error(world.public_read(internal_post["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


# --- Reduced public representation ----------------------------------------------------------


@pytest.mark.asyncio
async def test_public_reads_carry_only_the_reduced_representation(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", title="Picnic", body="All welcome", visibility="public")
    await world.comment(people["member_a"], post["id"], "See you there")

    payload = await world.public_read(post["id"])

    assert set(payload) == PUBLIC_KEYS
    assert payload["fellowship"] == {"id": str(world.fellowship_id), "name": "Northside"}
    assert payload["author"] == {"displayName": "Olive"}
    assert (payload["kind"], payload["title"], payload["body"], payload["gathering"]) == ("post", "Picnic", "All welcome", None)
    listed = (await world.public_feed())["items"]
    assert listed == [payload]


@pytest.mark.asyncio
async def test_public_gatherings_omit_attendance_and_comments_but_keep_the_arrangement(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    one_time = await world.gathering(people["owner"], dated(format="hybrid", online=MEET), title="Christmas Eve", visibility="public")
    await world.rsvp(people["member_a"], one_time["id"], "attending")
    await world.rsvp(people["member_b"], one_time["id"], "unavailable")
    await world.comment(people["member_a"], one_time["id"], "Bringing cookies")
    assert (await world.read(people["owner"], one_time["id"]))["rsvp"]["counts"]["attending"] == 1

    payload = await world.public_read(one_time["id"])

    assert set(payload) == PUBLIC_KEYS
    assert one_time["gathering"]["online"] == MEET
    assert payload["gathering"] == {**one_time["gathering"], "online": None}
    assert payload["gathering"]["format"] == "hybrid"
    serialized = str(payload)
    for leaked in ("rsvp", "attending", "unavailable", "commentCount", "Bringing cookies", "viewer", "audience", "userId", "status", MEET["url"]):
        assert leaked not in serialized


@pytest.mark.asyncio
async def test_public_gatherings_keep_the_map_link_but_never_the_join_link(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    event = await world.gathering(people["owner"], weekly(format="hybrid", destination=LINKED, online=MEET), visibility="public")

    payload = await world.public_read(event["id"])
    items = await world.public_occurrences(event["id"], limit=2)

    assert payload["gathering"]["destination"] == LINKED_RESPONSE
    assert [rule["destination"] for rule in payload["gathering"]["rules"]] == [LINKED_RESPONSE]
    assert payload["gathering"]["online"] is None and payload["gathering"]["rules"][0]["online"] is None
    assert [(item["destination"], item["online"]) for item in items] == [(LINKED_RESPONSE, None), (LINKED_RESPONSE, None)]
    assert MEET["url"] not in str(payload) and MEET["url"] not in str(items)


@pytest.mark.asyncio
async def test_public_regular_gathering_occurrences_follow_exceptions_without_rsvp(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-12-01")
    world, people, _, _ = await public_world(monkeypatch)
    friday = await world.gathering(people["owner"], weekly(format="hybrid", online=MEET), visibility="public")
    await apply_occurrence(world, people["owner"], friday["id"], original_date="2026-12-04", action="cancel")
    one_time = await world.gathering(people["owner"], dated(), visibility="public")
    internal = await world.gathering(people["owner"], weekly())

    page = await world.public_occurrence_page(friday["id"], limit=2)

    assert [(item["originalDate"], item["isCancelled"]) for item in page["items"]] == [("2026-12-04", True), ("2026-12-11", False)]
    assert page["nextAfter"] == "2026-12-11"
    assert all("rsvp" not in item for item in page["items"])
    assert [item["online"] for item in page["items"]] == [None, None] and page["items"][1]["format"] == "hybrid"
    assert (await occurrences(world, people["owner"], friday["id"], after="2026-12-04", limit=1))[0]["online"] == MEET
    await expect_error(world.public_occurrences(one_time["id"]), 400, FellowshipErrorCode.NOT_A_REGULAR_GATHERING)
    await expect_error(world.public_occurrences(internal["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_public_occurrence_pages_forward_and_refuse_bad_paging(monkeypatch) -> None:
    freeze_occurrence_today(monkeypatch, "2026-12-01")
    world, people, _, _ = await public_world(monkeypatch)
    friday = await world.gathering(people["owner"], weekly(), visibility="public")

    first = await world.public_occurrence_page(friday["id"], limit=2)
    second = await world.public_occurrence_page(friday["id"], after=first["nextAfter"], limit=2)
    larger = await world.public_occurrence_page(friday["id"], limit=4)
    assert [item["originalDate"] for item in first["items"] + second["items"]] == [item["originalDate"] for item in larger["items"]]
    assert all(item["online"] is None for item in larger["items"])
    await expect_error(world.public_occurrence_page(friday["id"], limit=0), 400, FellowshipErrorCode.INVALID_OCCURRENCE_PAGE)
    await expect_error(world.public_occurrence_page(friday["id"], limit=51), 400, FellowshipErrorCode.INVALID_OCCURRENCE_PAGE)
    await expect_error(world.public_occurrence_page(friday["id"], after="nope"), 400, FellowshipErrorCode.INVALID_OCCURRENCE_PAGE)


# --- What is never publicly readable --------------------------------------------------------


@pytest.mark.asyncio
async def test_unpublished_withdrawn_hidden_and_restricted_records_are_not_found_publicly(monkeypatch) -> None:
    world, people, group_a, _ = await public_world(monkeypatch)
    withdrawn = await world.publish(people["owner"], kind="post", body="Gone", visibility="public")
    hidden = await world.publish(people["admin"], kind="announcement", body="Hidden", visibility="public")
    internal = await world.publish(people["owner"], kind="post", body="Members only")
    restricted = await world.publish(people["owner"], kind="post", groups=[group_a], body="Group A")
    prayer = await world.publish(people["member_a"], kind="prayer", body="Pray for me")
    visible = await world.publish(people["owner"], kind="post", body="Still public", visibility="public")
    await world.withdraw(people["owner"], withdrawn["id"])
    await world.hide(people["owner"], hidden["id"])

    for publication_id in (withdrawn["id"], hidden["id"], internal["id"], restricted["id"], prayer["id"], str(uuid4())):
        await expect_error(world.public_read(publication_id), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    assert await world.public_ids() == [visible["id"]]

    # The same id under another Fellowship is not found either.
    other = world.add_fellowship("Elsewhere")
    await expect_error(world.public_read(visible["id"], fellowship_id=other), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    assert (await world.public_feed(fellowship_id=other))["items"] == []


@pytest.mark.asyncio
async def test_dissolved_or_unknown_fellowships_have_no_public_reads(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", visibility="public")

    await expect_error(world.public_feed(fellowship_id=uuid4()), 404, FellowshipErrorCode.NOT_FOUND)
    await world.dissolve(people["owner"])

    await expect_error(world.public_feed(), 404, FellowshipErrorCode.NOT_FOUND)
    await expect_error(world.public_read(post["id"]), 404, FellowshipErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_public_content_outlives_its_authors_membership(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["admin"], kind="post", body="Open to all", visibility="public")

    await world.leave(people["admin"])

    assert (await world.public_read(post["id"]))["body"] == "Open to all"


@pytest.mark.asyncio
async def test_public_list_filters_and_pages_only_public_kinds(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    for index in range(3):
        await world.publish(people["owner"], kind="post", body=f"Post {index}", visibility="public")
    regular = await world.gathering(people["owner"], weekly(), visibility="public")

    page = await world.public_feed(kind="post", page=1, page_size=2)
    assert (page["page"], page["pageSize"], page["total"], page["totalPages"], len(page["items"])) == (1, 2, 3, 2, 1)
    assert await world.public_ids(gathering_schedule="regular") == [regular["id"]]
    for kind in ("prayer", "share", "unknown"):
        await expect_error(world.public_feed(kind=kind), 400, FellowshipErrorCode.INVALID_PUBLICATION_KIND)


# --- Anonymous and cross-actor interaction --------------------------------------------------


def test_public_routes_are_read_only() -> None:
    methods = {method for route in public_router_module.router.routes for method in route.methods}
    assert methods == {"GET"}


@pytest.mark.asyncio
async def test_anonymous_readers_get_no_interaction_rights(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", visibility="public")
    gathering = await world.gathering(people["owner"], dated(), visibility="public")
    monkeypatch.setattr(publications_router_module, "get_user_context", lambda: None)
    fellowship_id, service = world.fellowship_id, world.publication_service

    attempts = [
        add_comment(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), request=AddCommentRequest(body="Hi"), publication_service=service),
        list_comments(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), page=0, page_size=50, publication_service=service),
        pray(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        rsvp(fellowship_id=fellowship_id, publication_id=UUID(gathering["id"]), request=RsvpRequest(answer="attending"), publication_service=service),
        edit_publication(
            fellowship_id=fellowship_id, publication_id=UUID(post["id"]), request=EditPublicationRequest(body="Mine now"), publication_service=service
        ),
        withdraw_publication(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        hide_publication(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        pin_publication(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
    ]
    for attempt in attempts:
        with pytest.raises(ApiBaseException) as raised:
            await attempt
        assert raised.value.status_code == 401
    assert (await world.public_read(post["id"]))["body"] == "Hello"
    assert (await world.read(people["owner"], post["id"]))["commentCount"] == 0


@pytest.mark.asyncio
async def test_signed_in_non_members_cannot_act_on_public_publications(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", visibility="public")
    announcement = await world.publish(people["owner"], kind="announcement", visibility="public")
    gathering = await world.gathering(people["owner"], dated(), visibility="public")
    outsider = world.outsider()
    world.act_as(outsider)
    fellowship_id, service = world.fellowship_id, world.publication_service

    attempts = [
        world.read(outsider, post["id"]),
        add_comment(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), request=AddCommentRequest(body="Hi"), publication_service=service),
        list_comments(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), page=0, page_size=50, publication_service=service),
        pray(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        rsvp(fellowship_id=fellowship_id, publication_id=UUID(gathering["id"]), request=RsvpRequest(answer="attending"), publication_service=service),
        edit_publication(
            fellowship_id=fellowship_id, publication_id=UUID(post["id"]), request=EditPublicationRequest(body="Mine now"), publication_service=service
        ),
        withdraw_publication(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        hide_publication(fellowship_id=fellowship_id, publication_id=UUID(post["id"]), publication_service=service),
        pin_publication(fellowship_id=fellowship_id, publication_id=UUID(announcement["id"]), publication_service=service),
    ]
    for attempt in attempts:
        await expect_error(attempt, 403, FellowshipErrorCode.NOT_MEMBER)

    after = await world.public_read(post["id"])
    assert (after["body"], after["editedAt"]) == ("Hello", None)
    assert (await world.read(people["owner"], gathering["id"]))["rsvp"]["counts"] == {"attending": 0, "uncertain": 0, "unavailable": 0}


@pytest.mark.asyncio
async def test_members_cannot_edit_withdraw_or_hide_someone_elses_public_publication(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", visibility="public")

    for name in ("member_a", "leader_a"):
        await expect_error(world.edit(people[name], post["id"], body="Rewritten"), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.withdraw(people[name], post["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
        await expect_error(world.hide(people[name], post["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)

    assert (await world.public_read(post["id"]))["body"] == "Hello"


@pytest.mark.asyncio
async def test_former_members_read_public_content_but_cannot_act_on_it(monkeypatch) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", visibility="public")
    await world.leave(people["member_a"])

    assert (await world.public_read(post["id"]))["id"] == post["id"]
    await expect_error(world.comment(people["member_a"], post["id"]), 403, FellowshipErrorCode.NOT_MEMBER)


# --- Over real HTTP, with no Authorization header ---------------------------------------------


@pytest.fixture
def http_client():
    """Public and member publication routers on a FastAPI app with the repo's error envelope, backed by a World's real service."""
    from dependency_injector import providers
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from portal.container import Container
    from portal.exceptions.api_error_response import api_exception_response
    from portal.libs.depends.rate_limiters import READ_RATE_LIMITERS, WRITE_RATE_LIMITERS

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.public_fellowship_publications", "portal.routers.apis.v1.fellowship_publications"])
    app = FastAPI()
    app.include_router(public_router_module.router, prefix="/api/v1/public/fellowships")
    app.include_router(publications_router_module.router, prefix="/api/v1/fellowships")
    app.dependency_overrides.update({dependency.dependency: lambda: None for dependency in [*READ_RATE_LIMITERS, *WRITE_RATE_LIMITERS]})

    @app.exception_handler(ApiBaseException)
    async def handle(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    def build(world: World) -> TestClient:
        container.fellowship_publication_service.override(providers.Object(world.publication_service))
        return TestClient(app)

    yield build
    container.unwire()


@pytest.mark.asyncio
async def test_anonymous_http_reads_get_the_reduced_json_and_cannot_post(monkeypatch, http_client) -> None:
    world, people, _, _ = await public_world(monkeypatch)
    post = await world.publish(people["owner"], kind="post", title="Picnic", body="All welcome", visibility="public")
    hidden = await world.publish(people["owner"], kind="post", body="Hidden", visibility="public")
    await world.hide(people["owner"], hidden["id"])
    monkeypatch.setattr(publications_router_module, "get_user_context", lambda: None)
    client = http_client(world)
    base = f"/api/v1/public/fellowships/{world.fellowship_id}/publications"

    listed = client.get(base, params={"page_size": 10})
    detail = client.get(f"{base}/{post['id']}")
    missing = client.get(f"{base}/{hidden['id']}")

    assert listed.status_code == 200 and [item["id"] for item in listed.json()["items"]] == [post["id"]]
    assert detail.status_code == 200 and set(detail.json()) == PUBLIC_KEYS
    assert "data" not in detail.json()
    assert (missing.status_code, missing.json()["error_code"]) == (404, "FELLOWSHIP_PUBLICATION_NOT_FOUND")
    assert client.post(base, json={"kind": "post", "body": "Hi", "audience": {"scope": "fellowship"}}).status_code == 405
    member_comment = client.post(f"/api/v1/fellowships/{world.fellowship_id}/publications/{post['id']}/comments", json={"body": "Hi"})
    assert member_comment.status_code == 401
