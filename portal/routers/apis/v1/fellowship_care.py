"""Member care (ADR 0017 / ROO-141 / ROO-194).

Mounted under `/fellowships`. Every member manages only their own request at `/care/request`.
Owners and Admins manage care across the Fellowship, Group Leaders within their own Group, under
`/care/members`; nobody manages their own care there. Managers clear tracking with DELETE on
`…/tracking` without changing the member's request.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, status

from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.application.fellowship.mappers import (
    care_record_list_to_api,
    care_record_to_api,
    care_request_to_api,
    my_care_request_to_api,
    update_care_tracking_to_command,
)
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_care import (
    CareRecordListResponse,
    CareRecordResponse,
    CareRequestResponse,
    MyCareRequestResponse,
    UpdateCareTrackingRequest,
)

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/{fellowship_id}/care/request",
    response_model=MyCareRequestResponse,
    response_model_by_alias=True,
    operation_id="get_my_care_request",
    summary="Read my open care request",
)
@inject
async def get_my_care_request(
    fellowship_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> MyCareRequestResponse:
    return my_care_request_to_api(await care_service.get_my_request(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@router.post(
    "/{fellowship_id}/care/request",
    response_model=CareRequestResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="submit_care_request",
    summary="Request care for myself (returns the open request when one exists)",
)
@inject
async def submit_care_request(
    fellowship_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> CareRequestResponse:
    return care_request_to_api(await care_service.submit_request(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@router.delete(
    "/{fellowship_id}/care/request",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="cancel_care_request",
    summary="Cancel my open care request",
)
@inject
async def cancel_care_request(fellowship_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])):
    await care_service.cancel_request(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id)


@router.get(
    "/{fellowship_id}/care/members",
    response_model=CareRecordListResponse,
    response_model_by_alias=True,
    operation_id="list_care_records",
    summary="List care records within my authority (Owner/Admin: Fellowship; Group Leader: own Group)",
)
@inject
async def list_care_records(
    fellowship_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> CareRecordListResponse:
    return care_record_list_to_api(await care_service.list_records(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@router.get(
    "/{fellowship_id}/care/members/{user_id}",
    response_model=CareRecordResponse,
    response_model_by_alias=True,
    operation_id="get_care_record",
    summary="Read one member's care request and tracking (care managers)",
)
@inject
async def get_care_record(
    fellowship_id: UUID, user_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> CareRecordResponse:
    return care_record_to_api(await care_service.get_record(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, user_id=user_id))


@router.post(
    "/{fellowship_id}/care/members/{user_id}/acknowledgement",
    response_model=CareRecordResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="acknowledge_care_request",
    summary="Acknowledge a member's open care request without cancelling it (care managers)",
)
@inject
async def acknowledge_care_request(
    fellowship_id: UUID, user_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> CareRecordResponse:
    return care_record_to_api(await care_service.acknowledge_request(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, user_id=user_id))


@router.put(
    "/{fellowship_id}/care/members/{user_id}/tracking",
    response_model=CareRecordResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_care_tracking",
    summary="Identify a need for care or change its follow-up state (care managers)",
)
@inject
async def update_care_tracking(
    fellowship_id: UUID,
    user_id: UUID,
    request: UpdateCareTrackingRequest,
    care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service]),
) -> CareRecordResponse:
    command = update_care_tracking_to_command(fellowship_id, user_id, request)
    return care_record_to_api(await care_service.update_tracking(auth_user_id=_auth_user_id(), command=command))


@router.delete(
    "/{fellowship_id}/care/members/{user_id}/tracking",
    response_model=CareRecordResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="clear_care_tracking",
    summary="Clear follow-up back to no tracking without changing the member's request (care managers)",
)
@inject
async def clear_care_tracking(
    fellowship_id: UUID, user_id: UUID, care_service: FellowshipCareService = Depends(Provide[Container.fellowship_care_service])
) -> CareRecordResponse:
    return care_record_to_api(await care_service.clear_tracking(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, user_id=user_id))
