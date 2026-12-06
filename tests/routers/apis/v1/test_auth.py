"""HTTP route contract for End-user and Admin authentication."""

import contextlib

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from portal.application.auth.app_auth_service import AppAuthService
from portal.application.auth.commands import AppOtpRequestCommand, AppOtpVerifyCommand
from portal.application.auth.results import OtpRequestResult
from portal.config import Configuration, settings
from portal.container import Container
from portal.domain.auth.constants import OtpDeliveryMode
from portal.domain.auth.otp_test_policy import OtpTestPolicy
from portal.exceptions.responses import ApiBaseException, UnauthorizedException
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.admin.v1.auth import router as admin_auth_router
from portal.routers.apis.v1.auth import router as app_auth_router
from tests.application.auth.test_app_auth_service import StubOtpTestPolicySource, _build_service


def _post_paths(router) -> set[str]:
    return {route.path for route in router.routes if isinstance(route, APIRoute) and "POST" in route.methods}


def test_end_user_password_register_and_login_routes_are_unreachable() -> None:
    post_paths = _post_paths(app_auth_router)

    assert "/register" not in post_paths
    assert "/login" not in post_paths


def test_admin_password_login_route_remains_available() -> None:
    assert "/login" in _post_paths(admin_auth_router)


def test_end_user_apple_login_route_is_available_without_an_admin_equivalent() -> None:
    assert "/apple" in _post_paths(app_auth_router)
    assert "/apple" not in _post_paths(admin_auth_router)


class StubAppAuthService:
    def __init__(self, delivery_mode: OtpDeliveryMode = OtpDeliveryMode.EMAIL):
        self._delivery_mode = delivery_mode
        self.requested: list[AppOtpRequestCommand] = []

    async def request_otp(self, command: AppOtpRequestCommand) -> OtpRequestResult:
        self.requested.append(command)
        return OtpRequestResult(message="acknowledged", delivery_mode=self._delivery_mode)

    async def verify_otp(self, command: AppOtpVerifyCommand):
        raise UnauthorizedException(detail="Invalid or expired passcode")


@pytest.fixture
def otp_client():
    container = Container()
    container.wire(modules=["portal.routers.apis.v1.auth"])
    app = FastAPI()
    app.include_router(app_auth_router, prefix="/auth")
    app.dependency_overrides.update({dependency.dependency: lambda: None for dependency in WRITE_RATE_LIMITERS})

    @app.exception_handler(ApiBaseException)
    async def handle_api_exception(_request, exc: ApiBaseException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    def build(service: StubAppAuthService | AppAuthService) -> TestClient:
        container.app_auth_service.override(service)
        return TestClient(app)

    yield build
    container.unwire()


@pytest.mark.parametrize("delivery_mode", ["email", "fixed"])
def test_otp_request_reports_the_selected_mode_in_camel_case_without_a_wrapper(otp_client, delivery_mode: str) -> None:
    response = otp_client(StubAppAuthService(OtpDeliveryMode(delivery_mode))).post("/auth/otp", json={"email": "alice@test.example.com"})

    assert response.status_code == 200
    assert response.json() == {"message": "acknowledged", "deliveryMode": delivery_mode}


def test_otp_request_ignores_client_attempts_to_select_the_mode(otp_client) -> None:
    service = StubAppAuthService()

    response = otp_client(service).post(
        "/auth/otp", json={"email": "jay@example.com", "deliveryMode": "fixed", "delivery_mode": "fixed"}, headers={"X-Delivery-Mode": "fixed"}
    )

    assert response.json()["deliveryMode"] == "email"
    assert service.requested == [AppOtpRequestCommand(email="jay@example.com")]


@pytest.mark.parametrize("body", ['{"email": "jay@example.com", "code": "482913"}', '{"email": "jay@example.com", "code": "482913"'], ids=["json", "malformed"])
def test_otp_verification_never_logs_the_submitted_code(otp_client, caplog: pytest.LogCaptureFixture, body: str) -> None:
    caplog.set_level("DEBUG")

    with contextlib.suppress(UnauthorizedException):
        otp_client(StubAppAuthService()).post("/auth/otp/verify", content=body, headers={"Content-Type": "application/json"})

    assert "/auth/otp/verify" in caplog.text
    assert "482913" not in caplog.text


def _eligible_policy(*rules: str) -> OtpTestPolicy:
    return OtpTestPolicy(project_id="rooted-app-dev", test_mode_enabled=True, allowlist=rules)


@pytest.mark.parametrize("environment", ["dev", "stg"])
@pytest.mark.parametrize("email", ["test001@test.local", "test010@test.local"])
def test_fixed_test_local_identity_completes_otp_request_and_verify_login_in_dev_and_stg(
    otp_client, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, environment: str, email: str
) -> None:
    caplog.set_level("DEBUG")
    monkeypatch.setattr(settings, "ENV", environment)
    monkeypatch.setattr(settings, "OTP_FIXED_CODE", "654321")
    service, user_repo, end_user_repo, prefs_repo, mailer, _store = _build_service(StubOtpTestPolicySource(_eligible_policy(email)))
    client = otp_client(service)

    request_response = client.post("/auth/otp", json={"email": email})
    assert request_response.status_code == 200
    assert request_response.json()["deliveryMode"] == "fixed"
    assert "654321" not in request_response.json()["message"]
    assert mailer.sent == []

    verify_response = client.post("/auth/otp/verify", json={"email": email, "code": "654321"})
    assert verify_response.status_code == 200
    payload = verify_response.json()
    assert payload["token"]["accessToken"] == "access-token"
    assert payload["token"]["refreshToken"] == "refresh-token"
    assert payload["member"]["email"] == email
    assert "654321" not in caplog.text

    # First-login provisioning created a passwordless End user with preferences.
    credential = user_repo.by_email[email]
    assert credential.password_hash is None
    assert credential.is_admin is False
    provisioned_end_user_id = str(end_user_repo.by_auth_user_id[credential.id].id)
    assert payload["member"]["id"] == provisioned_end_user_id
    assert end_user_repo.by_auth_user_id[credential.id].id in prefs_repo.by_user_id

    # Single-use consumption still rejects a replay of the same fixed challenge.
    replay_response = client.post("/auth/otp/verify", json={"email": email, "code": "654321"})
    assert replay_response.status_code == 401

    # Subsequent sign-in reuses the existing End user rather than provisioning another.
    assert client.post("/auth/otp", json={"email": f"  {email.upper()}  "}).status_code == 200
    second_login = client.post("/auth/otp/verify", json={"email": f"  {email.upper()}  ", "code": "654321"})
    assert second_login.status_code == 200
    assert second_login.json()["member"]["id"] == provisioned_end_user_id


@pytest.mark.parametrize("index", range(1, 11))
def test_all_ten_fixed_test_local_identities_are_accepted_on_otp_request_and_verify_in_stg(otp_client, monkeypatch: pytest.MonkeyPatch, index: int) -> None:
    email = f"test{index:03d}@test.local"
    monkeypatch.setattr(settings, "ENV", "stg")
    service = StubAppAuthService(OtpDeliveryMode.FIXED)
    client = otp_client(service)

    assert client.post("/auth/otp", json={"email": email}).status_code == 200
    assert service.requested == [AppOtpRequestCommand(email=email)]
    # Verify reaches the service (401 from stub) rather than failing validation (422).
    assert client.post("/auth/otp/verify", json={"email": email, "code": "123456"}).status_code == 401


@pytest.mark.parametrize(
    "policy",
    [
        None,
        OtpTestPolicy(project_id="rooted-app-dev", test_mode_enabled=False, allowlist=("test001@test.local",)),
        OtpTestPolicy(project_id="rooted-app-dev", test_mode_enabled=True, allowlist=("test002@test.local",)),
        OtpTestPolicy(project_id="rooted-app-prod", test_mode_enabled=True, allowlist=("test001@test.local",)),
    ],
    ids=["missing-policy", "disabled", "not-allowlisted", "wrong-project"],
)
def test_accepting_fixed_test_local_email_does_not_authorize_fixed_code_when_policy_denies_it(
    otp_client, monkeypatch: pytest.MonkeyPatch, policy: OtpTestPolicy | None
) -> None:
    monkeypatch.setattr(settings, "ENV", "stg")
    monkeypatch.setattr(settings, "OTP_FIXED_CODE", "123456")
    service, *_rest, mailer, _store = _build_service(StubOtpTestPolicySource(policy))
    client = otp_client(service)

    request_response = client.post("/auth/otp", json={"email": "test001@test.local"})
    assert request_response.status_code == 200
    assert request_response.json()["deliveryMode"] == "email"
    assert len(mailer.sent) == 1

    # The fixed code cannot redeem an emailed challenge.
    verify_response = client.post("/auth/otp/verify", json={"email": "test001@test.local", "code": "123456"})
    assert verify_response.status_code == 401


def _assert_otp_validation_rejects(otp_client, email: str) -> None:
    service = StubAppAuthService(OtpDeliveryMode.FIXED)
    client = otp_client(service)

    assert client.post("/auth/otp", json={"email": email}).status_code == 422
    assert client.post("/auth/otp/verify", json={"email": email, "code": "123456"}).status_code == 422
    assert service.requested == []


@pytest.mark.parametrize("environment", ["prod", "PROD", "production", "DEV", "STG", " stg", "staging", "test", "local", ""])
def test_production_and_unknown_environments_reject_fixed_test_local_identities(otp_client, monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    monkeypatch.setattr(settings, "ENV", environment)
    _assert_otp_validation_rejects(otp_client, "test001@test.local")


def test_unset_environment_rejects_fixed_test_local_identities(otp_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.setattr("portal.serializers.apis.v1.auth.settings", Configuration())
    _assert_otp_validation_rejects(otp_client, "test001@test.local")


@pytest.mark.parametrize(
    "email",
    [
        "test000@test.local",
        "test011@test.local",
        "test1@test.local",
        "test01@test.local",
        "alice@test.local",
        "test001+qa@test.local",
        "test001@sub.test.local",
        "test001@other.local",
    ],
)
def test_non_target_reserved_domain_identities_remain_rejected_in_stg(otp_client, monkeypatch: pytest.MonkeyPatch, email: str) -> None:
    monkeypatch.setattr(settings, "ENV", "stg")
    _assert_otp_validation_rejects(otp_client, email)


def test_ordinary_email_otp_journey_and_invalid_email_rejection_remain_unchanged(otp_client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "prod")
    service, *_rest, mailer, _store = _build_service(StubOtpTestPolicySource(_eligible_policy("jay@example.com")))
    client = otp_client(service)

    assert client.post("/auth/otp", json={"email": "not-an-email"}).status_code == 422

    request_response = client.post("/auth/otp", json={"email": "jay@example.com"})
    assert request_response.status_code == 200
    assert request_response.json()["deliveryMode"] == "email"
    emailed_code = mailer.sent[-1][1]

    verify_response = client.post("/auth/otp/verify", json={"email": "jay@example.com", "code": emailed_code})
    assert verify_response.status_code == 200
    assert verify_response.json()["member"]["email"] == "jay@example.com"


def test_admin_sign_in_still_rejects_fixed_test_local_identities_in_stg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "stg")
    admin_app = FastAPI()
    admin_app.include_router(admin_auth_router, prefix="/admin/auth")
    client = TestClient(admin_app)

    response = client.post("/admin/auth/login", json={"email": "test001@test.local", "password": "password123"})

    assert response.status_code == 422
