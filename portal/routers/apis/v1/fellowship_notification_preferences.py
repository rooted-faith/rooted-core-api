"""Per-Fellowship notification preferences (ADR 0017 / ROO-143).

Mounted under `/fellowships`. Every member reads and changes only their own preferences. There is
deliberately no notification list here: the first release has no read/unread inbox.
"""

from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends

from portal.application.fellowship.fellowship_notification_preference_service import FellowshipNotificationPreferenceService
from portal.application.fellowship.mappers import notification_preferences_to_api, update_notification_preferences_to_command
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_notification_preferences import NotificationPreferencesResponse, UpdateNotificationPreferencesRequest

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/{fellowship_id}/notification-preferences",
    response_model=NotificationPreferencesResponse,
    response_model_by_alias=True,
    operation_id="get_notification_preferences",
    summary="Read my notification preferences for this Fellowship (only categories my role receives)",
)
@inject
async def get_notification_preferences(
    fellowship_id: UUID, preference_service: FellowshipNotificationPreferenceService = Depends(Provide[Container.fellowship_notification_preference_service])
) -> NotificationPreferencesResponse:
    return notification_preferences_to_api(await preference_service.get_preferences(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id))


@router.patch(
    "/{fellowship_id}/notification-preferences",
    response_model=NotificationPreferencesResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_notification_preferences",
    summary="Change some of my notification switches or pause all push for this Fellowship",
)
@inject
async def update_notification_preferences(
    fellowship_id: UUID,
    request: UpdateNotificationPreferencesRequest,
    preference_service: FellowshipNotificationPreferenceService = Depends(Provide[Container.fellowship_notification_preference_service]),
) -> NotificationPreferencesResponse:
    command = update_notification_preferences_to_command(fellowship_id, request)
    return notification_preferences_to_api(await preference_service.update_preferences(auth_user_id=_auth_user_id(), command=command))
