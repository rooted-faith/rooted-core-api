"""Reports on real PostgreSQL (ROO-145): one open report per reporter, one review per report, and the queue SQL.

Each simulated request runs the real services on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from types import SimpleNamespace
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio

from portal.application.fellowship.commands import ReportListQuery, ReportPublicationCommand, ReviewReportCommand
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.fellowship.fellowship_report_service import FellowshipReportService
from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode, ReportReason, ReportStatus
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_report_repository import FellowshipReportRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from tests.application.fellowship.test_fellowship_service import StubCapacitySettings
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_fellowship_description, skip_unless_report_privacy_disclosure
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_group_concurrency import add_member
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_publication_repository import publish


class CommittedWithAdmins(Committed):
    """Also creates platform Admin Users: auth credentials with no End user."""

    def __init__(self, session):
        super().__init__(session)
        self.admin_ids: list[UUID] = []

    async def platform_admin(self) -> UUID:
        admin_id = await self.session.fetchval(
            "INSERT INTO auth.\"user\" (email, is_admin, created_by, updated_by) VALUES ($1, true, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
        )
        self.admin_ids.append(admin_id)
        return admin_id

    async def cleanup(self) -> None:
        await super().cleanup()
        for admin_id in self.admin_ids:
            await self.session.fetchval("DELETE FROM auth.\"user\" WHERE id = $1 RETURNING id", admin_id)


@pytest_asyncio.fixture
async def committed():
    session = await open_session_or_skip()
    if await session.fetchval("SELECT to_regclass('fellowship.report') IS NULL"):
        await session.close()
        pytest.skip("ROO-145 table is not migrated yet (docs/migrations/roo-145-fellowship-reports-checklist.md)")
    await skip_unless_fellowship_description(session, close_on_skip=True)
    rows = CommittedWithAdmins(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


async def as_request(committed: Committed, call):
    """Run one request on its own connection; return the result or the API error code."""
    session = await open_session_or_skip()
    end_users = EndUsers(committed.end_users)
    fellowships, groups, publications = FellowshipRepository(session), FellowshipGroupRepository(session), FellowshipPublicationRepository(session)
    services = SimpleNamespace(
        groups=FellowshipGroupService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, capacity_settings=StubCapacitySettings()
        ),
        publications=FellowshipPublicationService(
            end_user_repository=end_users, fellowship_repository=fellowships, group_repository=groups, publication_repository=publications
        ),
        reports=FellowshipReportService(
            end_user_repository=end_users,
            fellowship_repository=fellowships,
            group_repository=groups,
            publication_repository=publications,
            report_repository=FellowshipReportRepository(session),
        ),
    )
    try:
        try:
            outcome = await call(services)
        except ApiBaseException as error:
            outcome = error.error_code
        await session.commit()
        return outcome
    finally:
        await session.close()


def report(committed: Committed, reporter: EndUser, publication_id: UUID, reason: str = "spam"):
    async def call(services):
        command = ReportPublicationCommand(fellowship_id=committed.fellowship_id, publication_id=publication_id, reason=reason)
        return (await services.reports.report_publication(auth_user_id=reporter.auth_user_id, command=command)).id

    return call


def review(admin_id: UUID, report_id: UUID, decision: str):
    async def call(services):
        return await services.reports.review_report(admin_user_id=admin_id, command=ReviewReportCommand(report_id=report_id, decision=decision))

    return call


async def open_rows(committed: Committed, publication_id: UUID) -> int:
    return await committed.session.fetchval(
        "SELECT count(*) FROM fellowship.report WHERE publication_id = $1 AND status = 'open' AND is_deleted = false", publication_id
    )


@pytest.mark.asyncio
async def test_concurrent_retries_leave_one_open_report_per_reporter(committed) -> None:
    owner = await committed.fellowship_with_owner()
    author, reporter = await add_member(committed), await add_member(committed)
    post = await as_request(committed, publish(committed, author))

    ids = await asyncio.gather(*(as_request(committed, report(committed, reporter, post)) for _ in range(6)))

    assert len(set(ids)) == 1 and isinstance(ids[0], UUID)
    assert await open_rows(committed, post) == 1
    await as_request(committed, report(committed, owner, post))
    assert await open_rows(committed, post) == 2


@pytest.mark.asyncio
async def test_concurrent_reviews_of_one_report_let_exactly_one_reviewer_decide(committed) -> None:
    await committed.fellowship_with_owner()
    author, reporter = await add_member(committed), await add_member(committed)
    post = await as_request(committed, publish(committed, author))
    report_id = await as_request(committed, report(committed, reporter, post))
    first, second = await committed.platform_admin(), await committed.platform_admin()

    outcomes = await asyncio.gather(as_request(committed, review(first, report_id, "dismiss")), as_request(committed, review(second, report_id, "hide")))

    refused = [outcome for outcome in outcomes if outcome == FellowshipErrorCode.REPORT_ALREADY_REVIEWED.value]
    [decided] = [outcome for outcome in outcomes if outcome not in refused]
    assert len(refused) == 1
    row = await committed.session.fetchrow("SELECT status, reviewed_by_admin_user_id FROM fellowship.report WHERE id = $1", report_id)
    assert (row["status"], row["reviewed_by_admin_user_id"]) == (decided.status.value, decided.reviewed_by_admin_user_id)
    publication_status = await committed.session.fetchval("SELECT status FROM fellowship.publication WHERE id = $1", post)
    # The losing reviewer wrote nothing: the publication is hidden only if the hide won.
    assert publication_status == ("hidden" if decided.status == ReportStatus.CONTENT_HIDDEN else "active")


@pytest.mark.asyncio
async def test_hide_closes_every_open_report_and_the_queue_sql_reads_the_target(committed) -> None:
    owner = await committed.fellowship_with_owner()
    author, reporter, another = await add_member(committed), await add_member(committed), await add_member(committed)
    post = await as_request(committed, publish(committed, author, kind="post"))
    other = await as_request(committed, publish(committed, owner, kind="announcement"))
    first = await as_request(committed, report(committed, reporter, post))
    second = await as_request(committed, report(committed, another, post, reason="hate"))
    elsewhere = await as_request(committed, report(committed, reporter, other))
    admin_id = await committed.platform_admin()

    async def queue(services, status="open"):
        return await services.reports.list_reports(query=ReportListQuery(status=status, page_size=100))

    page = await as_request(committed, queue)
    mine = [item for item in page.items if item.target.fellowship_id == committed.fellowship_id]
    assert [item.id for item in mine] == [first, second, elsewhere]
    assert [item.open_report_count for item in mine] == [2, 2, 1]
    assert (mine[0].target.fellowship_name, mine[0].target.kind.value, mine[0].target.status.value) == ("Race", "post", "active")

    detail = await as_request(committed, review(admin_id, first, "hide"))

    assert (detail.status, detail.target.status.value, detail.open_report_count) == (ReportStatus.CONTENT_HIDDEN, "hidden", 0)
    assert detail.content is not None and detail.content.body == f"post by {author.id}"
    rows = await committed.session.fetch("SELECT id, status, reviewed_by_admin_user_id FROM fellowship.report WHERE publication_id = $1", post)
    assert {(row["id"], row["status"], row["reviewed_by_admin_user_id"]) for row in rows} == {
        (first, "content_hidden", admin_id),
        (second, "content_hidden", admin_id),
    }
    hidden_by = await committed.session.fetchrow("SELECT status, status_changed_by_user_id FROM fellowship.publication WHERE id = $1", post)
    assert (hidden_by["status"], hidden_by["status_changed_by_user_id"]) == ("hidden", None)
    assert await open_rows(committed, other) == 1
    reviewed = await as_request(committed, lambda services: queue(services, "content_hidden"))
    assert {first, second} <= {item.id for item in reviewed.items}


@pytest.mark.asyncio
async def test_the_database_keeps_a_report_in_its_publications_fellowship(committed) -> None:
    await committed.fellowship_with_owner()
    author, reporter = await add_member(committed), await add_member(committed)
    post = await as_request(committed, publish(committed, author))
    other_fellowship = await committed.session.fetchval(
        "INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Other', 'test', 'test') RETURNING id"
    )
    try:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await committed.session.fetchval(
                "INSERT INTO fellowship.report (fellowship_id, publication_id, reporter_user_id, reason, created_by, updated_by)"
                " VALUES ($1, $2, $3, 'spam', 'test', 'test') RETURNING id",
                other_fellowship,
                post,
                reporter.id,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await committed.session.fetchval(
                "INSERT INTO fellowship.report (fellowship_id, publication_id, reporter_user_id, reason, status, created_by, updated_by)"
                " VALUES ($1, $2, $3, 'spam', 'dismissed', 'test', 'test') RETURNING id",
                committed.fellowship_id,
                post,
                reporter.id,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await committed.session.fetchval(
                "INSERT INTO fellowship.report (fellowship_id, publication_id, reporter_user_id, reason, created_by, updated_by)"
                " VALUES ($1, $2, $3, 'privacy', 'test', 'test') RETURNING id",
                committed.fellowship_id,
                post,
                reporter.id,
            )
    finally:
        await committed.session.fetchval("DELETE FROM fellowship.fellowship WHERE id = $1 RETURNING id", other_fellowship)


@pytest.mark.asyncio
async def test_privacy_disclosure_reason_round_trips_through_database_and_platform_reads(committed) -> None:
    await skip_unless_report_privacy_disclosure(committed.session)
    await committed.fellowship_with_owner()
    author, reporter = await add_member(committed), await add_member(committed)
    post = await as_request(committed, publish(committed, author, kind="post"))

    async def submit_privacy(services):
        command = ReportPublicationCommand(
            fellowship_id=committed.fellowship_id, publication_id=post, reason="privacy_disclosure", details="Shares my phone number"
        )
        return await services.reports.report_publication(auth_user_id=reporter.auth_user_id, command=command)

    receipt = await as_request(committed, submit_privacy)
    assert receipt.reason == ReportReason.PRIVACY_DISCLOSURE
    # Retrying while open with another reason returns the same report with its original privacy_disclosure reason.
    retry_id = await as_request(committed, report(committed, reporter, post, reason="harassment"))
    assert retry_id == receipt.id

    async def queue(services):
        return await services.reports.list_reports(query=ReportListQuery(status="open", page_size=100))

    async def detail(services):
        return await services.reports.get_report(report_id=receipt.id)

    page = await as_request(committed, queue)
    matching = [item for item in page.items if item.id == receipt.id]
    assert len(matching) == 1
    assert matching[0].reason == ReportReason.PRIVACY_DISCLOSURE

    full = await as_request(committed, detail)
    assert (full.reason, full.details, full.status) == (ReportReason.PRIVACY_DISCLOSURE, "Shares my phone number", ReportStatus.OPEN)
    assert full.reporter is not None and full.reporter.user_id == reporter.id
