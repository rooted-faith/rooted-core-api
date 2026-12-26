"""Private diary API routes (ROO-241).

Mounted under `/journal`. Every route requires a signed-in End user and scopes all reads and writes
strictly to the caller's own diary entries.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, status

from portal.application.journal.commands import DiaryListQuery
from portal.application.journal.diary_service import DiaryService
from portal.application.journal.mappers import create_diary_to_command, diary_page_to_api, diary_to_api, update_diary_to_command
from portal.container import Container
from portal.domain.journal.constants import DIARY_PAGE_SIZE_DEFAULT, DIARY_PAGE_SIZE_MAX
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.request_context import get_request_context
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.route_classes.auth_route import PrivateAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.journal import CreateDiaryRequest, DiaryPageResponse, DiaryResponse, UpdateDiaryRequest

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
    "/diaries",
    response_model=DiaryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="create_journal_diary",
    summary="Create a private diary entry",
)
@inject
async def create_diary(request: CreateDiaryRequest, diary_service: DiaryService = Depends(Provide[Container.diary_service])) -> DiaryResponse:
    result = await diary_service.create_diary(auth_user_id=_auth_user_id(), command=create_diary_to_command(request), time_zone=_time_zone())
    return diary_to_api(result)


@router.get(
    "/diaries",
    response_model=DiaryPageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_journal_diaries",
    summary="List the caller's private diary entries",
)
@inject
async def list_diaries(
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=DIARY_PAGE_SIZE_DEFAULT, ge=1, le=DIARY_PAGE_SIZE_MAX),
    diary_service: DiaryService = Depends(Provide[Container.diary_service]),
) -> DiaryPageResponse:
    result = await diary_service.list_diaries(auth_user_id=_auth_user_id(), query=DiaryListQuery(page=page, page_size=page_size))
    return diary_page_to_api(result)


@router.get(
    "/diaries/{diary_id}",
    response_model=DiaryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="get_journal_diary",
    summary="Get one of the caller's private diary entries",
)
@inject
async def get_diary(diary_id: UUID, diary_service: DiaryService = Depends(Provide[Container.diary_service])) -> DiaryResponse:
    result = await diary_service.get_diary(auth_user_id=_auth_user_id(), diary_id=diary_id)
    return diary_to_api(result)


@router.patch(
    "/diaries/{diary_id}",
    response_model=DiaryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_journal_diary",
    summary="Edit one of the caller's private diary entries",
)
@inject
async def update_diary(diary_id: UUID, request: UpdateDiaryRequest, diary_service: DiaryService = Depends(Provide[Container.diary_service])) -> DiaryResponse:
    result = await diary_service.update_diary(auth_user_id=_auth_user_id(), diary_id=diary_id, command=update_diary_to_command(request), time_zone=_time_zone())
    return diary_to_api(result)


@router.delete(
    "/diaries/{diary_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="delete_journal_diary",
    summary="Delete one of the caller's private diary entries",
)
@inject
async def delete_diary(diary_id: UUID, diary_service: DiaryService = Depends(Provide[Container.diary_service])) -> None:
    await diary_service.delete_diary(auth_user_id=_auth_user_id(), diary_id=diary_id)
