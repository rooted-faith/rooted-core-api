"""Report a Fellowship publication (ADR 0017 / ROO-145).

Mounted under `/fellowships`. Any current member who reads a publication may report it, except its
author. Reports go to the platform moderation queue (admin API); there is no member route that reads
reports back, so neither the author nor Fellowship managers ever see who reported. A report alone never
hides, deletes, or suspends anything: Owners, Admins, and Group Leaders still hide through `/hide`.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, status

from portal.application.fellowship.fellowship_report_service import FellowshipReportService
from portal.application.fellowship.mappers import report_publication_to_command, report_receipt_to_api
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_reports import ReportPublicationRequest, ReportReceiptResponse

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.post(
    "/{fellowship_id}/publications/{publication_id}/reports",
    status_code=status.HTTP_201_CREATED,
    response_model=ReportReceiptResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="report_fellowship_publication",
    summary="Report a publication you read to the platform moderators (not its author)",
)
@inject
async def report_publication(
    fellowship_id: UUID,
    publication_id: UUID,
    request: ReportPublicationRequest,
    report_service: FellowshipReportService = Depends(Provide[Container.fellowship_report_service]),
) -> ReportReceiptResponse:
    command = report_publication_to_command(fellowship_id, publication_id, request)
    return report_receipt_to_api(await report_service.report_publication(auth_user_id=_auth_user_id(), command=command))
