"""
Member End user API routes (ADR 0008).
"""

from typing import Optional
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, status

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.app.mappers import account_deletion_impact_to_api, preferences_result_to_api, update_preferences_to_command
from portal.application.app.preferences_service import PreferencesService
from portal.application.auth.commands import LogoutCommand
from portal.application.auth.refresh_token_service import RefreshTokenService
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import UserContext, get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.user import AccountDeletionImpactResponse, MemberPreferences, UpdateMemberPreferences

router: AuthRouter = AuthRouter()


def _user_context() -> UserContext:
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context


def _auth_user_id():
    return _user_context().user_id


@router.get("/me", response_model=MemberPreferences, response_model_by_alias=True, operation_id="get_member_preferences", summary="Get Preferences")
@inject
async def get_preferences(preferences_service: PreferencesService = Depends(Provide[Container.preferences_service])) -> MemberPreferences:
    return preferences_result_to_api(await preferences_service.get_preferences(auth_user_id=_auth_user_id()))


@router.patch(
    "/me",
    response_model=MemberPreferences,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_member_preferences",
    summary="Update Preferences",
)
@inject
async def update_preferences(
    request: UpdateMemberPreferences, preferences_service: PreferencesService = Depends(Provide[Container.preferences_service])
) -> MemberPreferences:
    result = await preferences_service.update_preferences(auth_user_id=_auth_user_id(), command=update_preferences_to_command(request))
    return preferences_result_to_api(result)


@router.get(
    "/me/deletion-impact",
    response_model=AccountDeletionImpactResponse,
    response_model_by_alias=True,
    operation_id="get_account_deletion_impact",
    summary="Explain what deleting my account removes, keeps, and still requires",
)
@inject
async def get_account_deletion_impact(
    account_deletion_service: AccountDeletionService = Depends(Provide[Container.account_deletion_service]),
) -> AccountDeletionImpactResponse:
    return account_deletion_impact_to_api(await account_deletion_service.get_deletion_impact(auth_user_id=_auth_user_id()))


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="delete_member_account",
    summary="Delete my End-user account",
    description=(
        "Permanently delete the caller's End user. The App confirms with the person first, using deletion-impact; "
        "owned Fellowships must be transferred or dissolved first (409 ACCOUNT_OWNS_FELLOWSHIPS). Signs this session out."
    ),
)
@inject
async def delete_account(
    account_deletion_service: AccountDeletionService = Depends(Provide[Container.account_deletion_service]),
    refresh_token_service: RefreshTokenService = Depends(Provide[Container.refresh_token_service]),
) -> None:
    user_context = _user_context()
    # The payload was verified by the auth middleware; family_id is the session's refresh-token family.
    family_id: Optional[str] = (user_context.token_payload or {}).get("family_id")
    await account_deletion_service.delete_account(auth_user_id=user_context.user_id, session_family_id=UUID(str(family_id)) if family_id else None)
    if user_context.token:
        await refresh_token_service.logout_member(LogoutCommand(access_token=user_context.token))
