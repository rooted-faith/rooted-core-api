"""Journey review read route (ROO-248).

Mounted under `/journal`. Requires a signed-in End user and reads only the caller's own records.
"""

from datetime import date
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, status

from portal.application.journal.commands import JourneyReviewQuery
from portal.application.journal.mappers import journey_review_to_api
from portal.application.journal.review_service import JourneyReviewService
from portal.container import Container
from portal.domain.journal.constants import ReviewPeriod
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.request_context import get_resolved_locale_code, get_resolved_locale_id
from portal.libs.contexts.user_context import get_user_context
from portal.route_classes.auth_route import PrivateAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.journal import JourneyReviewResponse

router: AuthRouter = AuthRouter(require_auth=True, optional_auth=False, route_class=PrivateAuthRoute)


def _auth_user_id() -> UUID:
    user_context = get_user_context()
    if user_context is None or user_context.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/review",
    response_model=JourneyReviewResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="get_journal_review",
    summary="Read all of the caller's diaries, devotion responses, and prayer progress in one week or month",
)
@inject
async def get_review(
    anchor_date: date = Query(..., alias="date", description="Any local calendar date inside the wanted period; today for the current one"),
    period: ReviewPeriod = Query(default=ReviewPeriod.WEEK),
    review_service: JourneyReviewService = Depends(Provide[Container.journey_review_service]),
) -> JourneyReviewResponse:
    result = await review_service.get_review(
        auth_user_id=_auth_user_id(),
        query=JourneyReviewQuery(period=period, date=anchor_date),
        locale_id=get_resolved_locale_id(),
        locale_code=get_resolved_locale_code(),
    )
    return journey_review_to_api(result)
