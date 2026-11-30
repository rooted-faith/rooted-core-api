"""Member token refresh (ROO-148): a credential whose End user was deleted no longer refreshes App sessions."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from portal.application.auth import refresh_token_service as service_module
from portal.application.auth.commands import RefreshTokenCommand
from portal.application.auth.refresh_token_service import RefreshTokenService
from portal.application.auth.results import RefreshTokenData, UserSensitive
from portal.domain.app.entities import EndUser
from portal.exceptions.responses import UnauthorizedException

APP_CODE = "rooted-app"


class StubRefreshTokens:
    def __init__(self, user_id: UUID):
        now = datetime.now(UTC)
        self.data = RefreshTokenData(
            id=uuid4(), user_id=user_id, device_id=uuid4(), family_id=uuid4(), token_hash="hash", expires_at=now + timedelta(days=1), last_used_at=now
        )

    async def rotate(self, refresh_token: str):
        return "next-refresh-token", self.data


class StubBindings:
    async def get_app_code(self, family_id: UUID) -> str:
        return APP_CODE

    async def bind(self, family_id: UUID, app_code: str) -> None:
        return None


class StubUsers:
    def __init__(self, user: UserSensitive):
        self.user = user

    async def get_sensitive_by_id(self, user_id: UUID):
        return self.user if user_id == self.user.id else None


class StubEndUsers:
    def __init__(self, end_user: EndUser | None):
        self.end_user = end_user

    async def get_by_auth_user_id(self, auth_user_id: UUID):
        return self.end_user if self.end_user and self.end_user.auth_user_id == auth_user_id else None


class StubJwt:
    def create_access_token(self, **kwargs) -> str:
        return "access-token"


def build(monkeypatch, *, has_end_user: bool) -> RefreshTokenService:
    monkeypatch.setattr(service_module, "resolve_request_app_code", lambda registry, required: APP_CODE)
    user = UserSensitive(id=uuid4(), email="staff@example.com", verified=True, is_active=True, is_admin=True)
    end_user = EndUser(id=uuid4(), auth_user_id=user.id) if has_end_user else None
    return RefreshTokenService(
        user_repository=StubUsers(user),
        jwt_provider=StubJwt(),
        refresh_token_provider=StubRefreshTokens(user.id),
        token_blacklist_provider=None,
        role_service=None,
        permission_service=None,
        member_web_app_registry=object(),
        member_refresh_app_binding_provider=StubBindings(),
        end_user_repository=StubEndUsers(end_user),
    )


@pytest.mark.asyncio
async def test_member_refresh_issues_tokens_while_the_end_user_exists(monkeypatch) -> None:
    result = await build(monkeypatch, has_end_user=True).refresh_member_token(RefreshTokenCommand(refresh_token="refresh-token"))

    assert (result.access_token, result.refresh_token) == ("access-token", "next-refresh-token")


@pytest.mark.asyncio
async def test_member_refresh_refuses_a_credential_whose_end_user_was_deleted(monkeypatch) -> None:
    # An Admin User who deleted their End user keeps the credential; their other App sessions must stop here, as sign-in does.
    with pytest.raises(UnauthorizedException):
        await build(monkeypatch, has_end_user=False).refresh_member_token(RefreshTokenCommand(refresh_token="refresh-token"))
