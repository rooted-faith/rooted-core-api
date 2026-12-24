"""Private App feedback in Support."""

from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, Response

from portal.application.feedback.admin_feedback_service import AdminFeedbackService
from portal.application.feedback.mappers import feedback_detail_to_api, feedback_page_to_api, feedback_query_to_command, feedback_update_to_command
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.consts.permission import Permission
from portal.libs.contexts.user_context import get_user_context
from portal.route_classes.auth_route import PrivateAuthRoute
from portal.routers.auth_router import AuthRouter
from portal.serializers.admin.v1.feedback import AdminFeedbackDetail, AdminFeedbackPages, AdminFeedbackQuery, AdminFeedbackUpdate

router = AuthRouter(is_admin=True, route_class=PrivateAuthRoute)


@router.get("", permissions=[Permission.SUPPORT_FEEDBACK.read], summary="Search App feedback, newest first")
@inject
async def list_feedback(
    response: Response, query: Annotated[AdminFeedbackQuery, Query()], service: AdminFeedbackService = Depends(Provide[Container.admin_feedback_service])
) -> AdminFeedbackPages:
    response.headers["Cache-Control"] = "private, no-store"
    return feedback_page_to_api(await service.list_feedback(feedback_query_to_command(query)))


@router.get("/{feedback_id}", permissions=[Permission.SUPPORT_FEEDBACK.read], summary="Read the submission and its private previews")
@inject
async def get_feedback(
    feedback_id: UUID, response: Response, service: AdminFeedbackService = Depends(Provide[Container.admin_feedback_service])
) -> AdminFeedbackDetail:
    response.headers["Cache-Control"] = "private, no-store"
    return feedback_detail_to_api(await service.get_feedback(feedback_id))


@router.patch("/{feedback_id}", permissions=[Permission.SUPPORT_FEEDBACK.modify], status_code=204, summary="Change status or internal note")
@inject
async def update_feedback(
    feedback_id: UUID, request: AdminFeedbackUpdate, service: AdminFeedbackService = Depends(Provide[Container.admin_feedback_service])
) -> None:
    actor = get_user_context()
    if actor is None or actor.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    await service.update_feedback(feedback_id=feedback_id, admin_user_id=actor.user_id, command=feedback_update_to_command(request))
