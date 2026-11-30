"""Platform moderation queue for Fellowship reports (ADR 0017 / ROO-145).

Platform RBAC only (`support:fellowship_report`): read for the queue and detail, update for review.
Fellowship roles grant nothing here, and reviewing needs no Fellowship membership.
"""

from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query

from portal.application.fellowship.fellowship_report_service import FellowshipReportService
from portal.application.fellowship.mappers import report_detail_to_api, report_page_to_api, report_query_to_command, report_review_to_command
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.consts.permission import Permission
from portal.libs.contexts.user_context import get_user_context
from portal.routers.auth_router import AuthRouter
from portal.serializers.admin.v1.fellowship_report import (
    AdminFellowshipReportDetail,
    AdminFellowshipReportPages,
    AdminFellowshipReportQuery,
    AdminFellowshipReportReview,
)

router: AuthRouter = AuthRouter(is_admin=True)


def _admin_user_id() -> UUID:
    user_context = get_user_context()
    if user_context is None or user_context.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    path="",
    response_model=AdminFellowshipReportPages,
    response_model_by_alias=True,
    permissions=[Permission.SUPPORT_FELLOWSHIP_REPORT.read],
    summary="Moderation queue: open reports oldest first; reviewed ones most recently reviewed first",
)
@inject
async def list_fellowship_reports(
    query: Annotated[AdminFellowshipReportQuery, Query()], report_service: FellowshipReportService = Depends(Provide[Container.fellowship_report_service])
) -> AdminFellowshipReportPages:
    return report_page_to_api(await report_service.list_reports(query=report_query_to_command(query)))


@router.get(
    path="/{report_id}",
    response_model=AdminFellowshipReportDetail,
    response_model_by_alias=True,
    permissions=[Permission.SUPPORT_FELLOWSHIP_REPORT.read],
    summary="One report with the reported publication as its author wrote it",
)
@inject
async def get_fellowship_report(
    report_id: UUID, report_service: FellowshipReportService = Depends(Provide[Container.fellowship_report_service])
) -> AdminFellowshipReportDetail:
    return report_detail_to_api(await report_service.get_report(report_id=report_id))


@router.post(
    path="/{report_id}/review",
    response_model=AdminFellowshipReportDetail,
    response_model_by_alias=True,
    permissions=[Permission.SUPPORT_FELLOWSHIP_REPORT.modify],
    summary="Dismiss the report, or hide the whole publication (closes every report open on it)",
)
@inject
async def review_fellowship_report(
    report_id: UUID, request: AdminFellowshipReportReview, report_service: FellowshipReportService = Depends(Provide[Container.fellowship_report_service])
) -> AdminFellowshipReportDetail:
    command = report_review_to_command(report_id, request)
    return report_detail_to_api(await report_service.review_report(admin_user_id=_admin_user_id(), command=command))
