"""App feedback submission (ROO-374, docs/api/app-feedback.md).

Guests and signed-in End users may both submit. A present but invalid token is refused, not treated as a guest.
"""

from typing import Annotated

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Form, status

from portal.application.feedback.feedback_service import FeedbackService
from portal.application.feedback.mappers import feedback_receipt_to_api, submit_feedback_to_command
from portal.container import Container
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS, DailyFeedbackQuota
from portal.route_classes.auth_route import UnloggedBodyAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.feedback import FeedbackReceiptResponse, SubmitFeedbackRequest

router: AuthRouter = AuthRouter(require_auth=False, optional_auth=True, route_class=UnloggedBodyAuthRoute)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FeedbackReceiptResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="submit_app_feedback",
    summary="Submit App feedback with up to three private images (sign-in optional)",
)
@inject
async def submit_feedback(
    request: Annotated[SubmitFeedbackRequest, Form(media_type="multipart/form-data")],
    quota: Annotated[DailyFeedbackQuota, Depends()],
    feedback_service: FeedbackService = Depends(Provide[Container.feedback_service]),
) -> FeedbackReceiptResponse:
    user_context = get_user_context()
    command = await submit_feedback_to_command(request)
    result = await feedback_service.submit(auth_user_id=user_context.user_id if user_context else None, command=command, quota=quota)
    return feedback_receipt_to_api(result)
