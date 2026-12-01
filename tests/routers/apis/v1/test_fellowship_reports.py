"""HTTP seam for reporting publications and the platform moderation queue (ROO-145).

Members report through the member handler as End users; platform Admin Users review through the admin
handlers with an admin identity that holds no Fellowship membership at all. The real report and
publication services share one in-memory store, so a platform hide is exactly what the next member or
public read sees.
"""

from uuid import UUID, uuid4

import pytest
from dependency_injector import providers
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from portal.application.fellowship.fellowship_report_service import FellowshipReportService
from portal.apps import get_public_application
from portal.container import Container
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, FellowshipRole, PublicationStatus, ReportReason, ReportStatus
from portal.domain.fellowship.entities import FellowshipReport, FellowshipReportRecord
from portal.libs.contexts.user_context import UserContext
from portal.routers.admin.v1.support import fellowship_report as admin_router_module
from portal.routers.admin.v1.support.fellowship_report import get_fellowship_report, list_fellowship_reports, review_fellowship_report
from portal.routers.apis.v1 import fellowship_reports as reports_router_module
from portal.routers.apis.v1.fellowship_reports import report_publication
from portal.serializers.admin.v1.fellowship_report import AdminFellowshipReportItem, AdminFellowshipReportQuery, AdminFellowshipReportReview
from portal.serializers.apis.v1.fellowship_reports import ReportPublicationRequest, ReportReceiptResponse
from tests.routers.apis.v1.test_app_support import (
    ADMIN,
    ADMIN_ID,
    VALID_TOKEN,
    _RecordingDb,
    _StubJwtProvider,
    _StubLocaleService,
    _StubPermissionChecker,
    _StubUserReadService,
)
from tests.routers.apis.v1.test_fellowship_gatherings import dated, weekly
from tests.routers.apis.v1.test_fellowship_groups import START, expect_error
from tests.routers.apis.v1.test_fellowship_publications import EVERYONE, setup
from tests.routers.apis.v1.test_public_fellowship_publications import World as PublicWorld


class StubReports:
    """In-memory reports; reads mirror the repository's joins, and one open report per reporter and publication."""

    def __init__(self, world: "World"):
        self.world = world
        self.rows: dict[UUID, FellowshipReport] = {}
        self.fellowship_names: dict[UUID, str] = {}

    async def insert_report(self, report: FellowshipReport) -> FellowshipReport:
        for existing in self.rows.values():
            if existing.status == ReportStatus.OPEN and (existing.publication_id, existing.reporter_user_id) == (
                report.publication_id,
                report.reporter_user_id,
            ):
                return existing
        self.rows[report.id] = report
        self.fellowship_names[report.fellowship_id] = self.world.fellowships.fellowships[report.fellowship_id].name
        return report

    def _record(self, report: FellowshipReport) -> FellowshipReportRecord:
        publication = self.world.publications.rows[report.publication_id]
        return FellowshipReportRecord(
            **report.model_dump(),
            fellowship_name=self.fellowship_names.get(report.fellowship_id),
            publication_kind=publication.kind,
            publication_status=publication.status,
            publication_audience_scope=publication.audience_scope,
            publication_visibility=publication.visibility,
            reporter_display_name=self.world.groups.display_names.get(report.reporter_user_id),
            open_report_count=sum(1 for item in self.rows.values() if item.publication_id == report.publication_id and item.status == ReportStatus.OPEN),
        )

    async def get_report(self, report_id: UUID):
        report = self.rows.get(report_id)
        return None if report is None else self._record(report)

    async def list_reports(self, *, status: ReportStatus, page: int, page_size: int):
        items = [item for item in self.rows.values() if item.status == status]
        if status == ReportStatus.OPEN:
            items.sort(key=lambda item: item.created_at)
        else:
            items.sort(key=lambda item: item.reviewed_at, reverse=True)
        return [self._record(item) for item in items[page * page_size : (page + 1) * page_size]], len(items)

    async def resolve_report(self, *, report_id: UUID, status: ReportStatus, reviewed_at, admin_user_id: UUID, note) -> bool:
        report = self.rows[report_id]
        if report.status != ReportStatus.OPEN:
            return False
        self.rows[report_id] = report.model_copy(
            update={"status": status, "reviewed_at": reviewed_at, "reviewed_by_admin_user_id": admin_user_id, "review_note": note}
        )
        return True

    async def resolve_open_reports(self, *, publication_id: UUID, status: ReportStatus, reviewed_at, admin_user_id: UUID, note) -> None:
        for report in list(self.rows.values()):
            if report.publication_id == publication_id and report.status == ReportStatus.OPEN:
                await self.resolve_report(report_id=report.id, status=status, reviewed_at=reviewed_at, admin_user_id=admin_user_id, note=note)


class World(PublicWorld):
    """Public-read world plus the member report route and the admin moderation routes."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.reports = StubReports(self)
        self.report_ticks = iter(range(10_000))
        self.report_service = FellowshipReportService(
            end_user_repository=self.end_users,
            fellowship_repository=self.fellowships,
            group_repository=self.groups,
            publication_repository=self.publications,
            report_repository=self.reports,
            clock=lambda: START.replace(minute=30, microsecond=next(self.report_ticks)),
        )
        # A platform Admin User: an auth credential with no End user and no Fellowship membership.
        self.platform_admin_id = uuid4()

    def act_as(self, end_user: EndUser) -> None:
        super().act_as(end_user)
        self.monkeypatch.setattr(reports_router_module, "get_user_context", lambda: UserContext(user_id=end_user.auth_user_id))

    def act_as_platform_admin(self, admin_user_id: UUID | None = None) -> None:
        context = UserContext(user_id=admin_user_id or self.platform_admin_id, is_admin=True, login_admin=True)
        self.monkeypatch.setattr(admin_router_module, "get_user_context", lambda: context)

    async def report(self, actor: EndUser, publication_id: str, *, reason: str = "harassment", details: str | None = None, fellowship_id=None) -> dict:
        self.act_as(actor)
        response = await report_publication(
            fellowship_id=fellowship_id or self.fellowship_id,
            publication_id=UUID(publication_id),
            request=ReportPublicationRequest(reason=reason, details=details),
            report_service=self.report_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def queue(self, *, status: str = "open", page: int = 0, page_size: int = 20) -> dict:
        self.act_as_platform_admin()
        response = await list_fellowship_reports(
            query=AdminFellowshipReportQuery(status=status, page=page, page_size=page_size), report_service=self.report_service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def detail(self, report_id: str) -> dict:
        self.act_as_platform_admin()
        response = await get_fellowship_report(report_id=UUID(report_id), report_service=self.report_service)
        return response.model_dump(mode="json", by_alias=True)

    async def review(self, report_id: str, decision: str, note: str | None = None) -> dict:
        self.act_as_platform_admin()
        response = await review_fellowship_report(
            report_id=UUID(report_id), request=AdminFellowshipReportReview(decision=decision, note=note), report_service=self.report_service
        )
        return response.model_dump(mode="json", by_alias=True)

    def status_of(self, publication_id: str) -> PublicationStatus:
        return self.publications.rows[UUID(publication_id)].status


async def report_world(monkeypatch):
    return await setup(monkeypatch, World)


async def one_of_each_kind(world: World, people) -> dict[str, str]:
    """A Fellowship-wide publication of every kind, each by someone allowed to publish it."""
    return {
        "post": (await world.publish(people["member_a"], kind="post", body="Picnic"))["id"],
        "share": (await world.publish(people["member_b"], kind="share", body="Today's verse"))["id"],
        "prayer": (await world.publish(people["unassigned"], kind="prayer", body="Please pray"))["id"],
        "announcement": (await world.publish(people["admin"], kind="announcement", body="Retreat"))["id"],
        "regular_gathering": (await world.gathering(people["admin"], weekly()))["id"],
        "one_time_gathering": (await world.gathering(world.owner, dated(), title="Christmas Eve"))["id"],
    }


# --- Reporting ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_publication_kind_is_reportable_and_a_retry_returns_the_same_report(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    publications = await one_of_each_kind(world, people)

    receipts = {}
    for name, publication_id in publications.items():
        receipt = await world.report(people["leader_a"], publication_id, reason="spam", details="  Selling things  ")
        assert set(receipt) == {"id", "publicationId", "reason", "status", "createdAt"}
        assert (receipt["publicationId"], receipt["reason"], receipt["status"]) == (publication_id, "spam", "open")
        assert await world.report(people["leader_a"], publication_id, reason="hate") == receipt
        receipts[name] = receipt["id"]

    queue = await world.queue()
    assert queue["total"] == len(publications)
    assert {item["target"]["kind"] for item in queue["items"]} == {"post", "share", "prayer", "announcement", "gathering"}
    assert [item["id"] for item in queue["items"]] == list(receipts.values())  # oldest first
    assert world.reports.rows[UUID(receipts["post"])].details == "Selling things"


@pytest.mark.asyncio
async def test_only_readers_report_and_never_their_own_publication(monkeypatch) -> None:
    world, people, group_a, _ = await report_world(monkeypatch)
    group_post = (await world.publish(people["member_a"], groups=[group_a]))["id"]
    other_fellowship = world.add_fellowship("Elsewhere")
    stranger = world.member_with_role(FellowshipRole.OWNER, fellowship_id=other_fellowship)
    withdrawn = (await world.publish(people["member_b"]))["id"]
    await world.withdraw(people["member_b"], withdrawn)

    for outsider in ("leader_b", "member_b", "unassigned"):
        await expect_error(world.report(people[outsider], group_post), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.report(people["owner"], withdrawn), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.report(people["owner"], str(uuid4())), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.report(stranger, group_post), 403, FellowshipErrorCode.NOT_MEMBER)
    # A publication id from another Fellowship is not found there, like one that never existed.
    await expect_error(world.report(stranger, group_post, fellowship_id=other_fellowship), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.report(people["member_a"], group_post), 403, FellowshipErrorCode.OWN_PUBLICATION_REPORT)
    await expect_error(world.report(people["owner"], group_post, reason="rude"), 400, FellowshipErrorCode.INVALID_REPORT_REASON)
    with pytest.raises(ValidationError):
        ReportPublicationRequest(reason="spam", reporter_user_id=str(people["owner"].id))
    assert world.reports.rows == {}

    readers = {name for name in EVERYONE if name != "member_a"} - {"leader_b", "member_b", "unassigned"}
    for name in readers:
        assert (await world.report(people[name], group_post))["status"] == "open"
    assert (await world.queue())["items"][0]["openReportCount"] == len(readers)


@pytest.mark.asyncio
async def test_viewer_can_report_is_true_for_every_reader_but_the_author(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"]))["id"]

    for name in EVERYONE:
        assert (await world.read(people[name], post))["viewer"]["canReport"] is (name != "member_a"), name


@pytest.mark.asyncio
async def test_group_leaders_hide_their_own_single_group_content_and_report_everything_wider(monkeypatch) -> None:
    world, people, group_a, group_b = await report_world(monkeypatch)
    own_group = (await world.publish(people["member_a"], groups=[group_a]))["id"]
    multi_group = (await world.publish(people["admin"], kind="announcement", groups=[group_a, group_b]))["id"]
    fellowship_wide = (await world.publish(people["member_b"]))["id"]

    for publication_id in (multi_group, fellowship_wide):
        viewer = (await world.read(people["leader_a"], publication_id))["viewer"]
        assert (viewer["canHide"], viewer["canReport"]) == (False, True)
        await expect_error(world.hide(people["leader_a"], publication_id), 403, FellowshipErrorCode.PERMISSION_DENIED)
        assert (await world.report(people["leader_a"], publication_id))["status"] == "open"
        assert world.status_of(publication_id) == PublicationStatus.ACTIVE

    await world.hide(people["leader_a"], own_group)
    assert world.status_of(own_group) == PublicationStatus.HIDDEN


@pytest.mark.asyncio
async def test_reports_alone_never_hide_delete_or_change_anything(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    public_post = (await world.publish(people["admin"], kind="post", body="Open house", visibility="public"))["id"]
    before = world.publications.rows[UUID(public_post)]

    for name in EVERYONE - {"admin"}:
        await world.report(people[name], public_post)

    assert world.publications.rows[UUID(public_post)] == before
    assert await world.readers(public_post, people) == EVERYONE
    assert (await world.public_read(public_post))["body"] == "Open house"
    assert world.in_fellowship(people["admin"])
    assert (await world.queue())["items"][0]["openReportCount"] == len(EVERYONE) - 1


@pytest.mark.asyncio
async def test_the_reporter_stays_unknown_to_the_author_and_fellowship_managers(monkeypatch) -> None:
    world, people, group_a, _ = await report_world(monkeypatch)
    post = (await world.publish(people["leader_a"], groups=[group_a]))["id"]
    reporter = people["member_a"]
    await world.report(reporter, post, details="Said something hurtful")

    for name in ("leader_a", "owner", "admin"):
        seen = str(await world.read(people[name], post)) + str(await world.feed(people[name]))
        for leak in (str(reporter.id), "Mia", "hurtful", "harassment", "'reports'", "reportCount", "reporter"):
            assert leak not in seen, (name, leak)

    # No member route reads a report back: the only member route is the submission.
    member_routes = [route for route in reports_router_module.router.routes if isinstance(route, APIRoute)]
    assert [(route.path, route.methods) for route in member_routes] == [("/{fellowship_id}/publications/{publication_id}/reports", {"POST"})]


@pytest.mark.asyncio
async def test_a_report_grants_the_reporter_no_further_access(monkeypatch) -> None:
    world, people, group_a, group_b = await report_world(monkeypatch)
    post = (await world.publish(people["leader_a"], groups=[group_a]))["id"]
    receipt = await world.report(people["member_a"], post)

    assert "body" not in receipt and "author" not in receipt
    await world.move(world.owner, people["member_a"], group_b)
    await expect_error(world.read(people["member_a"], post), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.report(people["member_a"], post), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    # The report keeps its target for platform review all the same.
    assert (await world.detail(receipt["id"]))["target"]["publicationId"] == post


# --- Platform review ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_platform_detail_shows_the_target_content_and_reporter_to_platform_admins(monkeypatch) -> None:
    world, people, group_a, _ = await report_world(monkeypatch)
    gathering = (await world.gathering(people["leader_a"], weekly(), groups=[group_a], title="Rude title", body="Rude body"))["id"]
    receipt = await world.report(people["member_a"], gathering, reason="harassment", details="Mocks a member")

    detail = await world.detail(receipt["id"])

    assert detail["target"] == {
        "fellowshipId": str(world.fellowship_id),
        "fellowshipName": "Northside",
        "publicationId": gathering,
        "kind": "gathering",
        "status": "active",
        "audienceScope": "groups",
        "visibility": "internal",
    }
    assert (detail["reason"], detail["status"], detail["details"], detail["openReportCount"]) == ("harassment", "open", "Mocks a member", 1)
    assert detail["reporter"] == {"userId": str(people["member_a"].id), "displayName": "Mia"}
    content = detail["content"]
    assert (content["title"], content["body"]) == ("Rude title", "Rude body")
    assert content["author"] == {"userId": str(people["leader_a"].id), "displayName": "Lia"}
    assert content["audience"]["groups"] == [{"id": group_a, "name": "A", "status": "active"}]
    assert content["gathering"]["schedule"] == "regular"
    assert (detail["reviewedAt"], detail["reviewedByAdminUserId"], detail["reviewNote"]) == (None, None, None)
    await expect_error(world.detail(str(uuid4())), 404, FellowshipErrorCode.REPORT_NOT_FOUND)


@pytest.mark.asyncio
async def test_dismissing_leaves_the_publication_and_a_report_is_reviewed_only_once(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"], body="Borderline"))["id"]
    first = await world.report(people["member_b"], post)
    second = await world.report(people["unassigned"], post)

    reviewed = await world.review(first["id"], "dismiss", note="  Not a violation  ")

    assert (reviewed["status"], reviewed["reviewNote"], reviewed["reviewedByAdminUserId"]) == ("dismissed", "Not a violation", str(world.platform_admin_id))
    assert reviewed["reviewedAt"] is not None
    assert world.status_of(post) == PublicationStatus.ACTIVE
    assert (await world.read(people["member_a"], post))["body"] == "Borderline"
    assert [item["id"] for item in (await world.queue())["items"]] == [second["id"]]
    assert [item["id"] for item in (await world.queue(status="dismissed"))["items"]] == [first["id"]]
    for decision in ("dismiss", "hide"):
        await expect_error(world.review(first["id"], decision), 409, FellowshipErrorCode.REPORT_ALREADY_REVIEWED)
    await expect_error(world.review(second["id"], "delete"), 400, FellowshipErrorCode.INVALID_REPORT_DECISION)
    await expect_error(world.queue(status="all"), 400, FellowshipErrorCode.INVALID_REPORT_STATUS)
    await expect_error(world.review(str(uuid4()), "dismiss"), 404, FellowshipErrorCode.REPORT_NOT_FOUND)
    # The reporter may report again once their earlier report is closed.
    assert (await world.report(people["member_b"], post))["id"] != first["id"]


@pytest.mark.asyncio
async def test_platform_hide_hides_the_whole_publication_for_members_and_the_public(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    public_post = (await world.publish(people["admin"], kind="announcement", body="Original text", visibility="public"))["id"]
    await world.pin(people["admin"], public_post)
    first = await world.report(people["member_a"], public_post)
    second = await world.report(people["member_b"], public_post)

    reviewed = await world.review(second["id"], "hide", note="Harassment")

    assert (reviewed["status"], reviewed["target"]["status"], reviewed["openReportCount"]) == ("content_hidden", "hidden", 0)
    assert world.publications.rows[UUID(public_post)].body == "Original text"
    assert world.publications.rows[UUID(public_post)].pinned_at is None
    # Everyone except the author and the Owners/Admins loses sight of it; the public copy is gone.
    assert await world.readers(public_post, people) == {"owner", "admin"}
    authored = await world.read(people["admin"], public_post)
    assert (authored["status"], authored["body"], authored["viewer"]["canComment"]) == ("hidden", "Original text", False)
    await expect_error(world.public_read(public_post), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    assert public_post not in await world.public_ids()
    # One hide answers every report that was open on it.
    assert (await world.detail(first["id"]))["status"] == "content_hidden"
    assert (await world.queue())["total"] == 0
    assert {item["id"] for item in (await world.queue(status="content_hidden"))["items"]} == {first["id"], second["id"]}


@pytest.mark.asyncio
async def test_a_fellowship_hide_leaves_reports_open_for_platform_review(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"]))["id"]
    receipt = await world.report(people["member_b"], post)

    await world.hide(world.owner, post)

    item = (await world.queue())["items"][0]
    assert (item["id"], item["status"], item["target"]["status"]) == (receipt["id"], "open", "hidden")
    assert (await world.review(receipt["id"], "hide"))["status"] == "content_hidden"
    assert world.status_of(post) == PublicationStatus.HIDDEN


@pytest.mark.asyncio
async def test_a_withdrawn_publication_is_dismissed_rather_than_hidden(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"]))["id"]
    receipt = await world.report(people["member_b"], post)
    await world.withdraw(people["member_a"], post)

    await expect_error(world.review(receipt["id"], "hide"), 409, FellowshipErrorCode.PUBLICATION_WITHDRAWN)
    assert world.status_of(post) == PublicationStatus.WITHDRAWN
    assert (await world.detail(receipt["id"]))["status"] == "open"
    assert (await world.review(receipt["id"], "dismiss"))["status"] == "dismissed"


@pytest.mark.asyncio
async def test_platform_review_needs_no_fellowship_role_and_fellowship_roles_grant_no_review(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"]))["id"]
    receipt = await world.report(people["member_b"], post)

    hidden_by = []
    set_status = world.publications.set_status

    async def recording_set_status(**kwargs) -> None:
        hidden_by.append(kwargs["changed_by_user_id"])
        await set_status(**kwargs)

    monkeypatch.setattr(world.publications, "set_status", recording_set_status)

    # The reviewer is an Admin User id with no End user and no membership anywhere.
    assert await world.end_users.get_by_auth_user_id(world.platform_admin_id) is None
    reviewed = await world.review(receipt["id"], "hide")
    assert reviewed["reviewedByAdminUserId"] == str(world.platform_admin_id)
    # The publication records no End user as the one who hid it; the report records the Admin User.
    assert (world.status_of(post), hidden_by) == (PublicationStatus.HIDDEN, [None])

    # Fellowship Owners reach no moderation queue: every admin route demands the platform permission.
    routes = {(route.path, frozenset(route.methods)): route for route in admin_router_module.router.routes if isinstance(route, APIRoute)}
    assert {key: route.endpoint.__auth_config__.permission_codes for key, route in routes.items()} == {
        ("", frozenset({"GET"})): ["support:fellowship_report:read"],
        ("/{report_id}", frozenset({"GET"})): ["support:fellowship_report:read"],
        ("/{report_id}/review", frozenset({"POST"})): ["support:fellowship_report:update"],
    }
    # Admin authentication, not End-user authentication; the member route is the reverse.
    assert all(route.endpoint.__auth_config__.is_admin for route in routes.values())
    assert not report_publication.__auth_config__.is_admin


@pytest.mark.asyncio
async def test_over_http_only_a_permitted_admin_sign_in_reaches_the_queue(monkeypatch) -> None:
    """Through the real middleware: an End-user token (even a Fellowship Owner's) is no admin sign-in, and RBAC gates each verb."""
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"]))["id"]
    receipt = await world.report(people["member_b"], post)
    permissions = _StubPermissionChecker()
    container = Container()
    container.db_session.override(providers.Callable(_RecordingDb()))
    container.locale_service.override(providers.Object(_StubLocaleService()))
    container.jwt_provider.override(providers.Object(_StubJwtProvider()))
    container.user_read_service.override(providers.Object(_StubUserReadService()))
    container.permission_checker.override(providers.Object(permissions))
    container.fellowship_report_service.override(providers.Object(world.report_service))
    queue_url = "/admin/api/v1/support/fellowship-reports"
    review_url = f"{queue_url}/{receipt['id']}/review"

    async with AsyncClient(transport=ASGITransport(app=get_public_application(container)), base_url="http://testserver") as client:
        assert (await client.get(queue_url)).status_code == 401
        assert (await client.get(queue_url, headers={"Authorization": f"Bearer {VALID_TOKEN}"})).status_code == 401
        assert (await client.get(queue_url, headers=ADMIN)).status_code == 403

        permissions.granted.add("support:fellowship_report:read")
        listed = await client.get(queue_url, headers=ADMIN)
        assert listed.status_code == 200 and [item["id"] for item in listed.json()["items"]] == [receipt["id"]]
        assert (await client.post(review_url, json={"decision": "hide"}, headers=ADMIN)).status_code == 403
        assert world.status_of(post) == PublicationStatus.ACTIVE

        permissions.granted.add("support:fellowship_report:update")
        reviewed = await client.post(review_url, json={"decision": "hide"}, headers=ADMIN)
        assert reviewed.status_code == 200
        assert (reviewed.json()["status"], reviewed.json()["reviewedByAdminUserId"]) == ("content_hidden", str(ADMIN_ID))
        assert world.status_of(post) == PublicationStatus.HIDDEN


@pytest.mark.asyncio
async def test_review_never_reads_withdrawn_text_and_never_hides_in_a_dissolved_fellowship(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    withdrawn = (await world.publish(people["member_a"], body="Taken back"))["id"]
    withdrawn_report = await world.report(people["member_b"], withdrawn)
    await world.withdraw(people["member_a"], withdrawn)

    detail = await world.detail(withdrawn_report["id"])
    assert (detail["target"]["status"], detail["content"]) == ("withdrawn", None)
    assert "Taken back" not in str(detail)

    post = (await world.publish(people["member_a"]))["id"]
    receipt = await world.report(people["member_b"], post)
    await world.dissolve(world.owner)

    assert (await world.detail(receipt["id"]))["target"]["fellowshipName"] == "Northside"
    await expect_error(world.review(receipt["id"], "hide"), 404, FellowshipErrorCode.NOT_FOUND)
    assert (world.status_of(post), (await world.detail(receipt["id"]))["status"]) == (PublicationStatus.ACTIVE, "open")
    assert (await world.review(receipt["id"], "dismiss"))["status"] == "dismissed"


@pytest.mark.asyncio
async def test_privacy_disclosure_reason_submits_reads_in_platform_and_retains_all_existing_reasons(monkeypatch) -> None:
    world, people, _, _ = await report_world(monkeypatch)
    post = (await world.publish(people["member_a"], title="Picnic photos", body="Picnic photos body."))["id"]

    # "privacy" is not a valid reason; "privacy_disclosure" is.
    await expect_error(world.report(people["member_b"], post, reason="privacy"), 400, FellowshipErrorCode.INVALID_REPORT_REASON)

    receipt = await world.report(people["member_b"], post, reason="privacy_disclosure", details="  Shares my phone number  ")
    assert set(receipt) == {"id", "publicationId", "reason", "status", "createdAt"}
    assert (receipt["publicationId"], receipt["reason"], receipt["status"]) == (post, "privacy_disclosure", "open")

    # Idempotent open-report behavior: retrying with another reason returns the same open report.
    assert await world.report(people["member_b"], post, reason="harassment") == receipt
    # No automatic hiding or punishment.
    assert world.status_of(post) == PublicationStatus.ACTIVE
    assert world.in_fellowship(people["member_a"])

    # Reporter and reason stay confidential from the author and Fellowship managers.
    for name in ("member_a", "owner", "admin"):
        seen = str(await world.read(people[name], post)) + str(await world.feed(people[name]))
        for leak in (str(people["member_b"].id), "privacy_disclosure", "phone number", "reporter"):
            assert leak not in seen, (name, leak)

    # Platform moderation queue and detail expose the distinct reason (and reporter only in detail).
    queue = await world.queue()
    assert queue["total"] == 1
    assert queue["items"][0]["reason"] == "privacy_disclosure"
    assert "reporter" not in queue["items"][0]

    detail = await world.detail(receipt["id"])
    assert (detail["reason"], detail["details"], detail["status"]) == ("privacy_disclosure", "Shares my phone number", "open")
    assert detail["reporter"]["userId"] == str(people["member_b"].id)

    # Every existing reason remains accepted alongside privacy_disclosure.
    expected_order = ["spam", "harassment", "hate", "sexual_content", "violence_or_harm", "privacy_disclosure", "other"]
    assert [reason.value for reason in ReportReason] == expected_order
    for reason in expected_order:
        other_post = (await world.publish(people["member_a"], body=f"Post for {reason}"))["id"]
        submitted = await world.report(people["member_b"], other_post, reason=reason)
        assert submitted["reason"] == reason

    # OpenAPI serializer descriptions advertise privacy_disclosure before other.
    for model in (ReportPublicationRequest, ReportReceiptResponse, AdminFellowshipReportItem):
        description = model.model_fields["reason"].description or ""
        assert "privacy_disclosure" in description
        assert description.index("privacy_disclosure") < description.index("other")
