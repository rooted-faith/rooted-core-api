"""Fellowship invitation and admission routes (ADR 0017 / ROO-125).

`router` is mounted under `/fellowships` (Owner/Admin management of one Fellowship, and the caller's own status there);
`invitation_router` is mounted under `/fellowship-invitations` (invitee entry by token);
`application_router` is mounted under `/fellowship-applications` (the applicant's own applications).
"""

from typing import Optional
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query

from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.mappers import (
    admission_result_to_api,
    application_list_to_api,
    application_result_to_api,
    invitation_list_to_api,
    invitation_preview_to_api,
    invitation_result_to_api,
    issue_invitation_to_command,
    join_by_invitation_to_command,
    my_application_list_to_api,
    my_fellowship_status_to_api,
)
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_admission import (
    AdmissionResponse,
    ApplicationListResponse,
    ApplicationResponse,
    InvitationListResponse,
    InvitationPreviewResponse,
    InvitationResponse,
    IssueInvitationRequest,
    JoinByInvitationRequest,
    MyApplicationListResponse,
    MyFellowshipStatusResponse,
)

router: AuthRouter = AuthRouter()
invitation_router: AuthRouter = AuthRouter()
application_router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.post(
    "/{fellowship_id}/invitations",
    response_model=InvitationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="issue_fellowship_invitation",
    summary="Issue Fellowship invitation (Owner/Admin)",
)
@inject
async def issue_invitation(
    fellowship_id: UUID,
    request: IssueInvitationRequest,
    admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service]),
) -> InvitationResponse:
    result = await admission_service.issue_invitation(auth_user_id=_auth_user_id(), command=issue_invitation_to_command(fellowship_id, request))
    return invitation_result_to_api(result)


@router.get(
    "/{fellowship_id}/invitations",
    response_model=InvitationListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_invitations",
    summary="List Fellowship invitations (Owner/Admin)",
)
@inject
async def list_invitations(
    fellowship_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> InvitationListResponse:
    return invitation_list_to_api(await admission_service.list_invitations(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@router.post(
    "/{fellowship_id}/invitations/{invitation_id}/revoke",
    response_model=InvitationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="revoke_fellowship_invitation",
    summary="Revoke Fellowship invitation link and QR code (Owner/Admin)",
)
@inject
async def revoke_invitation(
    fellowship_id: UUID, invitation_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> InvitationResponse:
    result = await admission_service.revoke_invitation(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, invitation_id=invitation_id)
    return invitation_result_to_api(result)


@invitation_router.get(
    "/{token}",
    response_model=InvitationPreviewResponse,
    response_model_by_alias=True,
    operation_id="resolve_fellowship_invitation",
    summary="Resolve a Fellowship invitation link or QR code",
)
@inject
async def resolve_invitation(
    token: str, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> InvitationPreviewResponse:
    return invitation_preview_to_api(await admission_service.resolve_invitation(auth_user_id=_auth_user_id(), token=token))


@invitation_router.post(
    "/{token}/join",
    response_model=AdmissionResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="join_fellowship_by_invitation",
    summary="Accept a Fellowship invitation (direct admission or approval application)",
)
@inject
async def join_by_invitation(
    token: str, request: JoinByInvitationRequest, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> AdmissionResponse:
    result = await admission_service.join_by_invitation(auth_user_id=_auth_user_id(), command=join_by_invitation_to_command(token, request))
    return admission_result_to_api(result)


@router.get(
    "/{fellowship_id}/applications",
    response_model=ApplicationListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_applications",
    summary="List admission applications (Owner/Admin)",
)
@inject
async def list_applications(
    fellowship_id: UUID,
    status: Optional[str] = Query(default="pending", description="pending (default) | approved | rejected | cancelled | all"),
    admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service]),
) -> ApplicationListResponse:
    result = await admission_service.list_applications(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, status=status)
    return application_list_to_api(result)


@router.post(
    "/{fellowship_id}/applications/{application_id}/approve",
    response_model=ApplicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="approve_fellowship_application",
    summary="Approve admission application (Owner/Admin)",
)
@inject
async def approve_application(
    fellowship_id: UUID, application_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> ApplicationResponse:
    result = await admission_service.approve_application(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, application_id=application_id)
    return application_result_to_api(result)


@router.post(
    "/{fellowship_id}/applications/{application_id}/reject",
    response_model=ApplicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="reject_fellowship_application",
    summary="Reject admission application (Owner/Admin)",
)
@inject
async def reject_application(
    fellowship_id: UUID, application_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> ApplicationResponse:
    result = await admission_service.reject_application(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, application_id=application_id)
    return application_result_to_api(result)


@router.get(
    "/{fellowship_id}/my-status",
    response_model=MyFellowshipStatusResponse,
    response_model_by_alias=True,
    operation_id="get_my_fellowship_status",
    summary="Get what one Fellowship is to me now",
)
@inject
async def get_my_fellowship_status(
    fellowship_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> MyFellowshipStatusResponse:
    return my_fellowship_status_to_api(await admission_service.get_my_status(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@application_router.get(
    "",
    response_model=MyApplicationListResponse,
    response_model_by_alias=True,
    operation_id="list_my_fellowship_applications",
    summary="List my latest Fellowship applications",
)
@inject
async def list_my_applications(
    admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service]),
) -> MyApplicationListResponse:
    return my_application_list_to_api(await admission_service.list_my_applications(auth_user_id=_auth_user_id()))


@application_router.post(
    "/{application_id}/withdraw",
    response_model=ApplicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="withdraw_fellowship_application",
    summary="Withdraw my pending Fellowship application",
)
@inject
async def withdraw_application(
    application_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> ApplicationResponse:
    return application_result_to_api(await admission_service.withdraw_application(auth_user_id=_auth_user_id(), application_id=application_id))


@application_router.post(
    "/{application_id}/dismiss",
    response_model=ApplicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="dismiss_fellowship_application_result",
    summary="Remove a rejected application result from my list",
)
@inject
async def dismiss_application_result(
    application_id: UUID, admission_service: FellowshipAdmissionService = Depends(Provide[Container.fellowship_admission_service])
) -> ApplicationResponse:
    return application_result_to_api(await admission_service.dismiss_application_result(auth_user_id=_auth_user_id(), application_id=application_id))
