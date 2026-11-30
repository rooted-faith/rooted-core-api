"""SQLAlchemy-backed persistence for reports on Fellowship publications (ROO-145).

Reads join the publication (kind, status, audience, visibility), the Fellowship (name, kept after
dissolution), and the reporter's display name for the platform queue. Nothing here writes a publication.
"""

from datetime import datetime
from typing import Optional
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import aliased

from portal.domain.fellowship.constants import ReportStatus
from portal.domain.fellowship.entities import FellowshipReport, FellowshipReportRecord
from portal.libs.database import Session
from portal.models.app import AppUserPreferences
from portal.models.fellowship import FellowshipFellowship, FellowshipPublication
from portal.models.fellowship import FellowshipReport as FellowshipReportModel


class FellowshipReportRepository:
    """One open report per reporter and publication; reviewed reports stay for the record."""

    def __init__(self, session: Session):
        self._session = session

    def _select(self):
        others = aliased(FellowshipReportModel)
        open_report_count = (
            sa.select(sa.func.count())
            .select_from(others)
            .where(others.publication_id == FellowshipReportModel.publication_id)
            .where(others.status == ReportStatus.OPEN.value)
            .where(others.is_deleted == False)
            .scalar_subquery()
        )
        return (
            self._session.select(
                FellowshipReportModel.id,
                FellowshipReportModel.fellowship_id,
                FellowshipReportModel.publication_id,
                FellowshipReportModel.reporter_user_id,
                FellowshipReportModel.reporter_membership_id,
                FellowshipReportModel.reason,
                FellowshipReportModel.details,
                FellowshipReportModel.status,
                FellowshipReportModel.created_at,
                FellowshipReportModel.reviewed_at,
                FellowshipReportModel.reviewed_by_admin_user_id,
                FellowshipReportModel.review_note,
                FellowshipFellowship.name.label("fellowship_name"),
                FellowshipPublication.kind.label("publication_kind"),
                FellowshipPublication.status.label("publication_status"),
                FellowshipPublication.audience_scope.label("publication_audience_scope"),
                FellowshipPublication.visibility.label("publication_visibility"),
                AppUserPreferences.display_name.label("reporter_display_name"),
                open_report_count.label("open_report_count"),
            )
            .select_from(FellowshipReportModel)
            .join(FellowshipPublication, FellowshipPublication.id == FellowshipReportModel.publication_id)
            # Dissolution soft-deletes the Fellowship; its name still tells the reviewer where the report came from.
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipReportModel.fellowship_id)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipReportModel.reporter_user_id)
            .where(FellowshipReportModel.is_deleted == False)
        )

    async def _get_open(self, *, publication_id: UUID, reporter_user_id: UUID) -> Optional[FellowshipReport]:
        return await (
            self._session.select(
                FellowshipReportModel.id,
                FellowshipReportModel.fellowship_id,
                FellowshipReportModel.publication_id,
                FellowshipReportModel.reporter_user_id,
                FellowshipReportModel.reporter_membership_id,
                FellowshipReportModel.reason,
                FellowshipReportModel.details,
                FellowshipReportModel.status,
                FellowshipReportModel.created_at,
            )
            .where(FellowshipReportModel.publication_id == publication_id)
            .where(FellowshipReportModel.reporter_user_id == reporter_user_id)
            .where(FellowshipReportModel.status == ReportStatus.OPEN.value)
            .where(FellowshipReportModel.is_deleted == False)
            .fetchrow(as_model=FellowshipReport)
        )

    async def insert_report(self, report: FellowshipReport) -> FellowshipReport:
        await (
            self._session.insert(FellowshipReportModel)
            .values(
                id=report.id,
                fellowship_id=report.fellowship_id,
                publication_id=report.publication_id,
                reporter_user_id=report.reporter_user_id,
                reporter_membership_id=report.reporter_membership_id,
                reason=report.reason.value,
                details=report.details,
                status=ReportStatus.OPEN.value,
                created_at=report.created_at,
            )
            .on_conflict_do_nothing(
                index_elements=[FellowshipReportModel.publication_id, FellowshipReportModel.reporter_user_id],
                index_where=sa.and_(FellowshipReportModel.status == ReportStatus.OPEN.value, FellowshipReportModel.is_deleted == False),
            )
            .execute()
        )
        # Inserted now or by an earlier try: either way the one open report on this pair is what the reporter gets.
        existing = await self._get_open(publication_id=report.publication_id, reporter_user_id=report.reporter_user_id)
        return existing or report

    async def get_report(self, report_id: UUID) -> Optional[FellowshipReportRecord]:
        return await self._select().where(FellowshipReportModel.id == report_id).fetchrow(as_model=FellowshipReportRecord)

    async def list_reports(self, *, status: ReportStatus, page: int, page_size: int) -> tuple[list[FellowshipReportRecord], int]:
        if status == ReportStatus.OPEN:
            order = [FellowshipReportModel.created_at.asc(), FellowshipReportModel.id.asc()]
        else:
            order = [FellowshipReportModel.reviewed_at.desc(), FellowshipReportModel.id.desc()]
        rows, total = await (
            self._select()
            .where(FellowshipReportModel.status == status.value)
            .order_by(order)
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(no_order_by=False, as_model=FellowshipReportRecord)
        )
        return list(rows or []), int(total or 0)

    async def resolve_report(self, *, report_id: UUID, status: ReportStatus, reviewed_at: datetime, admin_user_id: UUID, note: Optional[str]) -> bool:
        result = await (
            self._session.update(FellowshipReportModel)
            .values(status=status.value, reviewed_at=reviewed_at, reviewed_by_admin_user_id=admin_user_id, review_note=note)
            .where(FellowshipReportModel.id == report_id)
            .where(FellowshipReportModel.status == ReportStatus.OPEN.value)
            .where(FellowshipReportModel.is_deleted == False)
            .execute()
        )
        return result == "UPDATE 1"

    async def resolve_open_reports(
        self, *, publication_id: UUID, status: ReportStatus, reviewed_at: datetime, admin_user_id: UUID, note: Optional[str]
    ) -> None:
        await (
            self._session.update(FellowshipReportModel)
            .values(status=status.value, reviewed_at=reviewed_at, reviewed_by_admin_user_id=admin_user_id, review_note=note)
            .where(FellowshipReportModel.publication_id == publication_id)
            .where(FellowshipReportModel.status == ReportStatus.OPEN.value)
            .where(FellowshipReportModel.is_deleted == False)
            .execute()
        )
