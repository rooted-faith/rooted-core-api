"""Leave, remove, reentry restrictions, and dissolution (ADR 0017 / ROO-129).

Mounted under `/fellowships`. Any member may leave; Owners and Admins remove members and lift
reentry restrictions; only the Owner removes Admins or dissolves the Fellowship.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, status

from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.mappers import reentry_restriction_list_to_api
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_departure import ReentryRestrictionListResponse

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.post(
    "/{fellowship_id}/leave",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="leave_fellowship",
    summary="Leave a Fellowship",
)
@inject
async def leave_fellowship(fellowship_id: UUID, departure_service: FellowshipDepartureService = Depends(Provide[Container.fellowship_departure_service])):
    await departure_service.leave_fellowship(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id)


@router.delete(
    "/{fellowship_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="remove_fellowship_member",
    summary="Remove a member and restrict reentry (Owner/Admin; Admins: Owner only)",
)
@inject
async def remove_member(
    fellowship_id: UUID, user_id: UUID, departure_service: FellowshipDepartureService = Depends(Provide[Container.fellowship_departure_service])
):
    await departure_service.remove_member(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, user_id=user_id)


@router.get(
    "/{fellowship_id}/reentry-restrictions",
    response_model=ReentryRestrictionListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_reentry_restrictions",
    summary="List active reentry restrictions (Owner/Admin)",
)
@inject
async def list_reentry_restrictions(
    fellowship_id: UUID, departure_service: FellowshipDepartureService = Depends(Provide[Container.fellowship_departure_service])
) -> ReentryRestrictionListResponse:
    result = await departure_service.list_reentry_restrictions(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id)
    return reentry_restriction_list_to_api(result)


@router.delete(
    "/{fellowship_id}/reentry-restrictions/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="lift_fellowship_reentry_restriction",
    summary="Lift a reentry restriction (Owner/Admin)",
)
@inject
async def lift_reentry_restriction(
    fellowship_id: UUID, user_id: UUID, departure_service: FellowshipDepartureService = Depends(Provide[Container.fellowship_departure_service])
):
    await departure_service.lift_reentry_restriction(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, user_id=user_id)


@router.post(
    "/{fellowship_id}/dissolution",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="dissolve_fellowship",
    summary="Dissolve the Fellowship (Owner only)",
)
@inject
async def dissolve_fellowship(fellowship_id: UUID, departure_service: FellowshipDepartureService = Depends(Provide[Container.fellowship_departure_service])):
    await departure_service.dissolve_fellowship(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id)
