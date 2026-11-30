"""Report Fellowship publications and review the reports in the platform moderation queue (ADR 0017, ROO-145).

Two separate identities use this service. Members report through the member API as End users, with their
current membership checked like any other publication read. Platform Admin Users review through the admin
API, guarded by platform RBAC (`support:fellowship_report`); no Fellowship role reaches those methods, and
a platform review needs no Fellowship membership.

A report never changes a publication by itself. Only a reviewer's `hide` decision (or a Fellowship
manager's own hide, ROO-131) hides the whole publication, and nothing here rewrites or deletes it. The
reporter's identity is shown to platform Admin Users only: no member route ever reads a report back.
"""

from datetime import UTC, datetime
from enum import Enum
from typing import Callable, Optional, TypeVar
from uuid import UUID, uuid4

from portal.application.fellowship.commands import ReportListQuery, ReportPublicationCommand, ReviewReportCommand
from portal.application.fellowship.fellowship_publication_service import gathering_to_result
from portal.application.fellowship.results import (
    AudienceGroupResult,
    AudienceResult,
    PublicationAuthorResult,
    ReportDetailResult,
    ReportedContentResult,
    ReportPageResult,
    ReportReceiptResult,
    ReportReporterResult,
    ReportSummaryResult,
    ReportTargetResult,
)
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import FellowshipErrorCode, PublicationStatus, ReportDecision, ReportReason, ReportStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipReport, FellowshipReportRecord, Publication
from portal.domain.fellowship.ports import FellowshipGroupRepositoryPort, FellowshipReportRepositoryPort, FellowshipRepositoryPort, PublicationRepositoryPort
from portal.domain.fellowship.publication_policies import can_read_publication, can_report_publication
from portal.exceptions.responses import BadRequestException, ConflictErrorException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace

EnumT = TypeVar("EnumT", bound=Enum)


class FellowshipReportService:
    """Member reports in; platform review out."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        publication_repository: PublicationRepositoryPort,
        report_repository: FellowshipReportRepositoryPort,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._publication_repository = publication_repository
        self._report_repository = report_repository
        self._clock = clock or (lambda: datetime.now(UTC))

    # --- Parsing ---------------------------------------------------------------------------

    @staticmethod
    def _parse(enum: type[EnumT], field: str, value: str, error_code: FellowshipErrorCode) -> EnumT:
        try:
            return enum(value)
        except ValueError as exc:
            choices = ", ".join(item.value for item in enum)
            raise BadRequestException(detail=f"{field} must be one of {choices}", error_code=error_code.value) from exc

    @staticmethod
    def _already_reviewed() -> ConflictErrorException:
        return ConflictErrorException(detail="This report was already reviewed", error_code=FellowshipErrorCode.REPORT_ALREADY_REVIEWED.value)

    @staticmethod
    def _clean_optional_text(text: Optional[str]) -> Optional[str]:
        stripped = (text or "").strip()
        return stripped or None

    @staticmethod
    def _audience_groups(publication: Publication, groups: list[FellowshipGroup]) -> list[FellowshipGroup]:
        targets = set(publication.audience_group_ids)
        return [group for group in groups if group.id in targets]

    # --- Members ---------------------------------------------------------------------------

    @distributed_trace()
    async def report_publication(self, *, auth_user_id: UUID, command: ReportPublicationCommand) -> ReportReceiptResult:
        """File a report on a publication the caller reads; repeating it while open returns the same report."""
        reason = self._parse(ReportReason, "reason", command.reason, FellowshipErrorCode.INVALID_REPORT_REASON)
        details = self._clean_optional_text(command.details)
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        caller = await self._group_repository.get_member(fellowship_id=command.fellowship_id, user_id=end_user.id)
        if caller is None or await self._fellowship_repository.get_by_id(command.fellowship_id) is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        publication = await self._publication_repository.get_publication(fellowship_id=command.fellowship_id, publication_id=command.publication_id)
        groups = [] if publication is None else self._audience_groups(publication, await self._group_repository.list_groups(command.fellowship_id))
        # Reporting reveals nothing: what the caller cannot read is not found, exactly like a read.
        if publication is None or not can_read_publication(caller, publication, groups):
            raise NotFoundException(detail="Publication not found", error_code=FellowshipErrorCode.PUBLICATION_NOT_FOUND.value)
        if not can_report_publication(caller, publication, groups):
            raise ForbiddenException(
                detail="Withdraw your own publication instead of reporting it", error_code=FellowshipErrorCode.OWN_PUBLICATION_REPORT.value
            )
        report = await self._report_repository.insert_report(
            FellowshipReport(
                id=uuid4(),
                fellowship_id=command.fellowship_id,
                publication_id=publication.id,
                reporter_user_id=caller.user_id,
                reporter_membership_id=caller.membership_id,
                reason=reason,
                details=details,
                created_at=self._clock(),
            )
        )
        return ReportReceiptResult(id=report.id, publication_id=report.publication_id, reason=report.reason, status=report.status, created_at=report.created_at)

    # --- Platform Admin Users --------------------------------------------------------------

    @staticmethod
    def _summary_fields(record: FellowshipReportRecord) -> dict:
        return dict(
            id=record.id,
            reason=record.reason,
            status=record.status,
            created_at=record.created_at,
            reviewed_at=record.reviewed_at,
            target=ReportTargetResult(
                fellowship_id=record.fellowship_id,
                fellowship_name=record.fellowship_name,
                publication_id=record.publication_id,
                kind=record.publication_kind,
                status=record.publication_status,
                audience_scope=record.publication_audience_scope,
                visibility=record.publication_visibility,
            ),
            open_report_count=record.open_report_count,
        )

    async def _require_report(self, report_id: UUID) -> FellowshipReportRecord:
        record = await self._report_repository.get_report(report_id)
        if record is None:
            raise NotFoundException(detail="Report not found", error_code=FellowshipErrorCode.REPORT_NOT_FOUND.value)
        return record

    async def _content(self, record: FellowshipReportRecord) -> Optional[ReportedContentResult]:
        publication = await self._publication_repository.get_publication(fellowship_id=record.fellowship_id, publication_id=record.publication_id)
        # A withdrawal means nobody reads it afterwards, platform review included; the target still says it was withdrawn.
        if publication is None or publication.status == PublicationStatus.WITHDRAWN:
            return None
        groups = self._audience_groups(publication, await self._group_repository.list_groups(record.fellowship_id))
        return ReportedContentResult(
            title=publication.title,
            body=publication.body,
            lesson_date=publication.lesson_date,
            author=None
            if publication.author_user_id is None
            else PublicationAuthorResult(user_id=publication.author_user_id, display_name=publication.author_display_name),
            audience=AudienceResult(
                scope=publication.audience_scope, groups=[AudienceGroupResult(id=group.id, name=group.name, status=group.status) for group in groups]
            ),
            created_at=publication.created_at,
            edited_at=publication.edited_at,
            gathering=gathering_to_result(publication.gathering),
        )

    async def _detail(self, report_id: UUID) -> ReportDetailResult:
        record = await self._require_report(report_id)
        return ReportDetailResult(
            **self._summary_fields(record),
            details=record.details,
            review_note=record.review_note,
            reviewed_by_admin_user_id=record.reviewed_by_admin_user_id,
            reporter=None
            if record.reporter_user_id is None
            else ReportReporterResult(user_id=record.reporter_user_id, display_name=record.reporter_display_name),
            content=await self._content(record),
        )

    @distributed_trace()
    async def list_reports(self, *, query: ReportListQuery) -> ReportPageResult:
        status = self._parse(ReportStatus, "status", query.status, FellowshipErrorCode.INVALID_REPORT_STATUS)
        items, total = await self._report_repository.list_reports(status=status, page=query.page, page_size=query.page_size)
        return ReportPageResult(
            items=[ReportSummaryResult(**self._summary_fields(item)) for item in items],
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
        )

    @distributed_trace()
    async def get_report(self, *, report_id: UUID) -> ReportDetailResult:
        return await self._detail(report_id)

    @distributed_trace()
    async def review_report(self, *, admin_user_id: UUID, command: ReviewReportCommand) -> ReportDetailResult:
        """Dismiss one open report, or hide the whole publication and close every report open on it.

        Hiding never rewrites the text; an already hidden publication stays hidden. A publication its author
        withdrew cannot be hidden (it is already out of every reader's sight); dismiss the report instead.
        """
        decision = self._parse(ReportDecision, "decision", command.decision, FellowshipErrorCode.INVALID_REPORT_DECISION)
        note = self._clean_optional_text(command.note)
        record = await self._require_report(command.report_id)
        if record.status != ReportStatus.OPEN:
            raise self._already_reviewed()
        reviewed_at = self._clock()
        if decision == ReportDecision.DISMISS:
            if not await self._report_repository.resolve_report(
                report_id=record.id, status=ReportStatus.DISMISSED, reviewed_at=reviewed_at, admin_user_id=admin_user_id, note=note
            ):
                raise self._already_reviewed()
            return await self._detail(record.id)
        # Same lock as an author's withdrawal and a manager's hide, so the status read here is the one changed.
        if not await self._fellowship_repository.lock_fellowship(record.fellowship_id):
            # A dissolved Fellowship has no readers left to protect; nothing is written, and the report can still be dismissed.
            raise NotFoundException(detail="Fellowship not found; dismiss the report instead", error_code=FellowshipErrorCode.NOT_FOUND.value)
        publication = await self._publication_repository.get_publication(fellowship_id=record.fellowship_id, publication_id=record.publication_id)
        if publication is None or publication.status == PublicationStatus.WITHDRAWN:
            raise ConflictErrorException(
                detail="This publication was withdrawn or removed; dismiss the report instead", error_code=FellowshipErrorCode.PUBLICATION_WITHDRAWN.value
            )
        # Claim this report first: if another reviewer got there, nothing has been written yet.
        if not await self._report_repository.resolve_report(
            report_id=record.id, status=ReportStatus.CONTENT_HIDDEN, reviewed_at=reviewed_at, admin_user_id=admin_user_id, note=note
        ):
            raise self._already_reviewed()
        if publication.status == PublicationStatus.ACTIVE:
            await self._publication_repository.set_status(
                publication_id=publication.id, status=PublicationStatus.HIDDEN, changed_at=reviewed_at, changed_by_user_id=None
            )
        await self._report_repository.resolve_open_reports(
            publication_id=publication.id, status=ReportStatus.CONTENT_HIDDEN, reviewed_at=reviewed_at, admin_user_id=admin_user_id, note=note
        )
        return await self._detail(record.id)
