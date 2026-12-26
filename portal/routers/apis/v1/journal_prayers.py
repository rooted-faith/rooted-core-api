"""Personal prayer API routes: original and followups (ROO-245), status, archive, and deletion (ROO-246).

Mounted under `/journal`. Every route requires a signed-in End user and scopes all reads and writes strictly to
the caller's own prayers; another person's prayer or followup reads as not found.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, status

from portal.application.journal.commands import PersonalPrayerListQuery
from portal.application.journal.mappers import (
    add_followup_to_command,
    change_prayer_status_to_command,
    create_prayer_to_command,
    prayer_event_to_api,
    prayer_page_to_api,
    prayer_to_api,
    update_followup_to_command,
)
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.container import Container
from portal.domain.journal.constants import PRAYER_PAGE_SIZE_DEFAULT, PRAYER_PAGE_SIZE_MAX, PersonalPrayerFilter
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.request_context import get_request_context
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.route_classes.auth_route import PrivateAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.journal import (
    ChangePrayerStatusRequest,
    CreatePersonalPrayerRequest,
    PersonalPrayerPageResponse,
    PersonalPrayerResponse,
    PrayerEventResponse,
    PrayerFollowupRequest,
)

router: AuthRouter = AuthRouter(require_auth=True, optional_auth=False, route_class=PrivateAuthRoute)


def _auth_user_id() -> UUID:
    user_context = get_user_context()
    if user_context is None or user_context.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


def _time_zone() -> str | None:
    request_context = get_request_context()
    return request_context.headers.time_zone if request_context else None


@router.post(
    "/prayers",
    response_model=PersonalPrayerResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="create_journal_prayer",
    summary="Start a personal prayer with its original title and body",
)
@inject
async def create_prayer(
    request: CreatePersonalPrayerRequest, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> PersonalPrayerResponse:
    result = await prayer_service.create_prayer(auth_user_id=_auth_user_id(), command=create_prayer_to_command(request), time_zone=_time_zone())
    return prayer_to_api(result)


@router.get(
    "/prayers",
    response_model=PersonalPrayerPageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_journal_prayers",
    summary="List the caller's personal prayers, latest activity first",
)
@inject
async def list_prayers(
    prayer_filter: PersonalPrayerFilter = Query(
        default=PersonalPrayerFilter.ONGOING, alias="status", description="ongoing (default) | answered | released | all (every unarchived) | archived"
    ),
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=PRAYER_PAGE_SIZE_DEFAULT, ge=1, le=PRAYER_PAGE_SIZE_MAX),
    prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service]),
) -> PersonalPrayerPageResponse:
    query = PersonalPrayerListQuery(prayer_filter=prayer_filter, page=page, page_size=page_size)
    result = await prayer_service.list_prayers(auth_user_id=_auth_user_id(), query=query)
    return prayer_page_to_api(result)


@router.get(
    "/prayers/{prayer_id}",
    response_model=PersonalPrayerResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="get_journal_prayer",
    summary="Get one of the caller's personal prayers with its dated history",
)
@inject
async def get_prayer(prayer_id: UUID, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])) -> PersonalPrayerResponse:
    result = await prayer_service.get_prayer(auth_user_id=_auth_user_id(), prayer_id=prayer_id)
    return prayer_to_api(result)


@router.delete(
    "/prayers/{prayer_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="delete_journal_prayer",
    summary="Delete one of the caller's personal prayers with its whole history",
)
@inject
async def delete_prayer(prayer_id: UUID, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])) -> None:
    await prayer_service.delete_prayer(auth_user_id=_auth_user_id(), prayer_id=prayer_id)


@router.put(
    "/prayers/{prayer_id}/status",
    response_model=PersonalPrayerResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="change_journal_prayer_status",
    summary="Set the status of one of the caller's personal prayers and record the transition",
)
@inject
async def change_prayer_status(
    prayer_id: UUID, request: ChangePrayerStatusRequest, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> PersonalPrayerResponse:
    result = await prayer_service.change_status(
        auth_user_id=_auth_user_id(), prayer_id=prayer_id, command=change_prayer_status_to_command(request), time_zone=_time_zone()
    )
    return prayer_to_api(result)


@router.post(
    "/prayers/{prayer_id}/archive",
    response_model=PersonalPrayerResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="archive_journal_prayer",
    summary="Archive one of the caller's personal prayers; it becomes read-only and keeps its status",
)
@inject
async def archive_prayer(
    prayer_id: UUID, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> PersonalPrayerResponse:
    result = await prayer_service.archive_prayer(auth_user_id=_auth_user_id(), prayer_id=prayer_id, time_zone=_time_zone())
    return prayer_to_api(result)


@router.post(
    "/prayers/{prayer_id}/restore",
    response_model=PersonalPrayerResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="restore_journal_prayer",
    summary="Restore one of the caller's archived personal prayers with the status it had",
)
@inject
async def restore_prayer(
    prayer_id: UUID, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> PersonalPrayerResponse:
    result = await prayer_service.restore_prayer(auth_user_id=_auth_user_id(), prayer_id=prayer_id, time_zone=_time_zone())
    return prayer_to_api(result)


@router.post(
    "/prayers/{prayer_id}/followups",
    response_model=PrayerEventResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="add_journal_prayer_followup",
    summary="Add a dated followup to one of the caller's personal prayers",
)
@inject
async def add_followup(
    prayer_id: UUID, request: PrayerFollowupRequest, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> PrayerEventResponse:
    result = await prayer_service.add_followup(
        auth_user_id=_auth_user_id(), prayer_id=prayer_id, command=add_followup_to_command(request), time_zone=_time_zone()
    )
    return prayer_event_to_api(result)


@router.patch(
    "/prayers/{prayer_id}/followups/{followup_id}",
    response_model=PrayerEventResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_journal_prayer_followup",
    summary="Edit one followup of the caller's personal prayer",
)
@inject
async def update_followup(
    prayer_id: UUID,
    followup_id: UUID,
    request: PrayerFollowupRequest,
    prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service]),
) -> PrayerEventResponse:
    result = await prayer_service.update_followup(
        auth_user_id=_auth_user_id(), prayer_id=prayer_id, followup_id=followup_id, command=update_followup_to_command(request)
    )
    return prayer_event_to_api(result)


@router.delete(
    "/prayers/{prayer_id}/followups/{followup_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="delete_journal_prayer_followup",
    summary="Delete one followup of the caller's personal prayer",
)
@inject
async def delete_followup(
    prayer_id: UUID, followup_id: UUID, prayer_service: PersonalPrayerService = Depends(Provide[Container.personal_prayer_service])
) -> None:
    await prayer_service.delete_followup(auth_user_id=_auth_user_id(), prayer_id=prayer_id, followup_id=followup_id)
