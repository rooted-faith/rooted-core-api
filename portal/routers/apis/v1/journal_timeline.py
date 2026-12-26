"""Mixed Journal timeline read routes (ROO-242).

Mounted under `/journal`. Every route requires a signed-in End user and reads only the caller's own
Diary entries and Daily devotion responses.
"""

from datetime import date
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, status

from portal.application.journal.commands import TimelineDatesQuery, TimelineQuery
from portal.application.journal.mappers import timeline_dates_to_api, timeline_page_to_api, timeline_record_to_api
from portal.application.journal.timeline_service import JournalTimelineService
from portal.container import Container
from portal.domain.journal.constants import TIMELINE_PAGE_SIZE_DEFAULT, TIMELINE_PAGE_SIZE_MAX, TIMELINE_QUERY_MAX_LENGTH, JournalSource
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.request_context import get_resolved_locale_code, get_resolved_locale_id
from portal.libs.contexts.user_context import get_user_context
from portal.route_classes.auth_route import PrivateAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.journal import TimelineDatesResponse, TimelinePageResponse, TimelineRecordResponse

router: AuthRouter = AuthRouter(require_auth=True, optional_auth=False, route_class=PrivateAuthRoute)


def _auth_user_id() -> UUID:
    user_context = get_user_context()
    if user_context is None or user_context.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/timeline",
    response_model=TimelinePageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_journal_timeline",
    summary="List the caller's diary entries and daily devotion responses, newest record date first",
)
@inject
async def list_timeline(
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=TIMELINE_PAGE_SIZE_DEFAULT, ge=1, le=TIMELINE_PAGE_SIZE_MAX),
    source: JournalSource | None = Query(default=None),
    record_date: date | None = Query(default=None, alias="date"),
    q: str | None = Query(default=None, max_length=TIMELINE_QUERY_MAX_LENGTH),
    timeline_service: JournalTimelineService = Depends(Provide[Container.journal_timeline_service]),
) -> TimelinePageResponse:
    result = await timeline_service.list_timeline(
        auth_user_id=_auth_user_id(),
        query=TimelineQuery(page=page, page_size=page_size, source=source, date=record_date, text=q),
        locale_id=get_resolved_locale_id(),
        locale_code=get_resolved_locale_code(),
    )
    return timeline_page_to_api(result)


@router.get(
    "/timeline/dates",
    response_model=TimelineDatesResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_journal_timeline_dates",
    summary="List the calendar dates in a range that have the caller's Journal records",
)
@inject
async def list_timeline_dates(
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
    source: JournalSource | None = Query(default=None),
    timeline_service: JournalTimelineService = Depends(Provide[Container.journal_timeline_service]),
) -> TimelineDatesResponse:
    result = await timeline_service.list_record_dates(
        auth_user_id=_auth_user_id(), query=TimelineDatesQuery(from_date=from_date, to_date=to_date, source=source)
    )
    return timeline_dates_to_api(result)


@router.get(
    "/timeline/{source}/{record_id}",
    response_model=TimelineRecordResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="get_journal_timeline_record",
    summary="Get one of the caller's Journal timeline records by source and id",
)
@inject
async def get_timeline_record(
    source: JournalSource, record_id: UUID, timeline_service: JournalTimelineService = Depends(Provide[Container.journal_timeline_service])
) -> TimelineRecordResponse:
    result = await timeline_service.get_timeline_record(
        auth_user_id=_auth_user_id(), source=source, record_id=record_id, locale_id=get_resolved_locale_id(), locale_code=get_resolved_locale_code()
    )
    return timeline_record_to_api(result)
