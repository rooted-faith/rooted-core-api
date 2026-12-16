"""What the assembled API reports to Sentry, read from serialized envelopes. No live Sentry calls (ROO-331)."""

import importlib
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
import sentry_sdk
from dependency_injector import providers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from portal.apps import get_public_application
from portal.container import Container
from portal.domain.auth.ports import OtpDeliveryError
from portal.exceptions.responses import ApiBaseException
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.libs.logger import logger
from portal.libs.sentry.scrubbing import scrub_event
from tests.application.auth.test_app_auth_service import StubOtpMailer, StubOtpTokenStore, _build_service
from tests.fixtures.sentry import CapturingTransport, start_sentry
from tests.middlewares.test_core_request_healthz import _AllowAllAppSupportService, _RecordingDb, _RecordingLocaleService

EMAIL = "synthetic.person@example.com"
PASSCODE = "482913"
CREDENTIAL = "synthetic-hunter2-credential"
JOURNAL_TEXT = "Synthetic private diary sentence"
INVITATION_TOKEN = "Abc-invitation_token"
OTP_URL = "/api/v1/auth/otp"
VERIFY_URL = "/api/v1/auth/otp/verify"


class Api:
    """The assembled public application, with only its database, Redis, and mail edges replaced."""

    def __init__(self, transport: CapturingTransport):
        self.transport = transport
        service, *_rest, mailer, token_store = _build_service()
        self.mailer: StubOtpMailer = mailer
        self.token_store: StubOtpTokenStore = token_store
        container = Container()
        container.db_session.override(providers.Callable(_RecordingDb()))
        container.locale_service.override(providers.Object(_RecordingLocaleService()))
        container.app_support_service.override(providers.Object(_AllowAllAppSupportService()))
        container.app_auth_service.override(providers.Object(service))
        self.app = get_public_application(container)
        self.mounted: dict[str, FastAPI] = {route.path: route.app for route in self.app.routes if getattr(route, "path", None) in ("/api", "/admin")}
        self.mounted["/api"].dependency_overrides.update({limiter.dependency: lambda: None for limiter in WRITE_RATE_LIMITERS})
        self.client = AsyncClient(transport=ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://testserver")

    def route(self, path: str, endpoint: Callable) -> str:
        """Add a POST route to the App API."""
        self.mounted["/api"].add_api_route(path, endpoint, methods=["POST"])
        return f"/api{path}"

    async def fail_with(self, error: Exception, **request: Any) -> dict[str, Any]:
        """Serve one request whose endpoint raises `error`, and return the only error event it produced."""

        async def failing() -> None:
            raise error

        response = await self.client.post(self.route("/v1/_failing", failing), **request)
        assert response.status_code == 500
        (event,) = self.transport.errors
        return event


@pytest_asyncio.fixture(params=[0.0, 1.0], ids=["tracing-off", "tracing-on"])
async def api(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Api]:
    transport = start_sentry(monkeypatch, traces_sample_rate=request.param)
    api = Api(transport)
    async with api.client:
        yield api
    sentry_sdk.init()


def _exceptions(event: dict[str, Any]) -> dict[str, str]:
    """Types and messages, without the group Starlette's middleware wraps around every propagating error."""
    return {value["type"]: value["value"] for value in event["exception"]["values"] if value["type"] != "ExceptionGroup"}


@pytest.mark.asyncio
async def test_unexpected_exception_is_reported_once_with_its_type_and_message(api: Api) -> None:
    event = await api.fail_with(RuntimeError("storage down"))

    assert _exceptions(event) == {"RuntimeError": "storage down"}


@pytest.mark.asyncio
async def test_exception_logged_before_it_propagates_is_still_reported_once(api: Api) -> None:
    async def logs_then_raises() -> None:
        try:
            raise RuntimeError("storage down")
        except RuntimeError as error:
            logger.exception(error)
            raise

    response = await api.client.post(api.route("/v1/_logs", logs_then_raises))

    assert response.status_code == 500
    assert [_exceptions(event) for event in api.transport.errors] == [{"RuntimeError": "storage down"}]


@pytest.mark.asyncio
async def test_otp_delivery_failure_is_reported_once_and_keeps_its_response_and_cleanup(api: Api) -> None:
    api.mailer.fail = True

    response = await api.client.post(OTP_URL, json={"email": EMAIL})

    assert response.status_code == 503
    assert response.json()["detail"] == "Unable to send the passcode, please try again later"
    assert api.token_store.challenges == {}
    (event,) = api.transport.errors
    assert event["tags"]["failure"] == "otp_delivery"
    assert _exceptions(event)["OtpDeliveryError"] == "provider down"
    assert EMAIL not in json.dumps(event)


@pytest.mark.asyncio
async def test_otp_delivery_failure_never_reports_the_email_or_passcode_it_mentions(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    sent_codes: list[str] = []

    async def rejects(email: str, code: str, *, locale: str | None) -> None:
        sent_codes.append(code)
        raise OtpDeliveryError(f"provider rejected {code} for {email}")

    monkeypatch.setattr(api.mailer, "send_otp", rejects)

    assert (await api.client.post(OTP_URL, json={"email": EMAIL})).status_code == 503

    (event,) = api.transport.errors
    serialized = json.dumps(event)
    assert "provider rejected" in serialized
    assert EMAIL not in serialized and sent_codes[0] not in serialized


@pytest.mark.asyncio
async def test_expected_outcomes_produce_no_error_event(api: Api) -> None:
    invalid_otp = await api.client.post(VERIFY_URL, json={"email": EMAIL, "code": PASSCODE})
    validation = await api.client.post(OTP_URL, json={"email": "not-an-email"})
    no_token = await api.client.get("/api/v1/journal/diaries")
    bad_token = await api.client.get("/api/v1/journal/diaries", headers={"Authorization": "Bearer not.a.jwt"})
    api.token_store.allow_requests = False
    throttled = await api.client.post(OTP_URL, json={"email": EMAIL})

    assert [response.status_code for response in (invalid_otp, validation, no_token, bad_token, throttled)] == [401, 422, 401, 401, 429]
    assert api.transport.errors == []


@pytest.mark.asyncio
async def test_other_handled_server_errors_produce_no_error_event(api: Api) -> None:
    async def unavailable() -> None:
        raise ApiBaseException(status_code=503, detail="Configured Bible version is unavailable")

    assert (await api.client.post(api.route("/v1/_unavailable", unavailable))).status_code == 503
    assert api.transport.errors == []


@pytest.mark.asyncio
async def test_unexpected_exception_converted_to_a_500_is_reported_once(api: Api) -> None:
    async def converts() -> None:
        try:
            raise RuntimeError("storage down")
        except RuntimeError as error:
            raise ApiBaseException(status_code=500, detail="Internal Server Error", debug_detail=str(error))

    assert (await api.client.post(api.route("/v1/_converts", converts))).status_code == 500
    (event,) = api.transport.errors
    assert _exceptions(event) == {"RuntimeError": "storage down", "ApiBaseException": "Internal Server Error"}


@pytest.mark.asyncio
async def test_exception_logged_before_it_is_wrapped_is_still_reported_once(api: Api) -> None:
    async def logs_then_wraps() -> None:
        try:
            raise RuntimeError("storage down")
        except RuntimeError as error:
            logger.exception(error)
            raise ValueError("could not save") from error

    assert (await api.client.post(api.route("/v1/_wraps", logs_then_wraps))).status_code == 500
    assert [_exceptions(event) for event in api.transport.errors] == [{"RuntimeError": "storage down"}]


@pytest.mark.parametrize(
    "text",
    [
        f"password={CREDENTIAL}",
        f"password '{CREDENTIAL}' rejected",
        json.dumps({"password": CREDENTIAL}),
        json.dumps(json.dumps({"password": f"two words {CREDENTIAL}"})),
        f"Cookie: a=1; session={CREDENTIAL}",
        f"Authorization: Token {CREDENTIAL}",
        f"Bearer {CREDENTIAL}",
        f"https://api.example.com/v1?key={CREDENTIAL}",
    ],
)
def test_credentials_are_masked_in_every_common_spelling(text: str) -> None:
    assert CREDENTIAL not in json.dumps(scrub_event({"message": f"refused {text}"}))


@pytest.mark.parametrize(
    "text", ["Resend rejected the message: HTTP 422", "RESEND_API_KEY is not configured", "user 019dd0c8-69fa-7657-87bb-3b7255f5c5ae missing"]
)
def test_safe_diagnostic_text_is_unchanged(text: str) -> None:
    assert scrub_event({"message": text}) == {"message": text}


@pytest.mark.asyncio
async def test_submitted_content_and_logged_bodies_never_reach_an_event(api: Api) -> None:
    class Body(BaseModel):
        email: str
        code: str
        password: str
        content: str

    async def failing(body: Body) -> None:
        local_copy = body.content  # noqa: F841
        logger.info({"http.request.body": body.model_dump()})
        raise RuntimeError("storage down")

    response = await api.client.post(
        api.route("/v1/_submitted", failing) + f"?q={CREDENTIAL}",
        json={"email": EMAIL, "code": PASSCODE, "password": CREDENTIAL, "content": JOURNAL_TEXT},
        headers={"Authorization": f"Bearer {CREDENTIAL}", "Cookie": f"session={CREDENTIAL}", "X-Custom": CREDENTIAL, "X-App-Build": "42"},
    )

    assert response.status_code == 500
    (event,) = api.transport.errors
    assert _exceptions(event) == {"RuntimeError": "storage down"}
    assert event["request"]["method"] == "POST"
    assert event["request"]["url"] == "http://testserver/api/v1/_submitted"
    assert event["request"]["headers"]["x-app-build"] == "42"
    assert event["breadcrumbs"]["values"]
    assert all("vars" not in frame for value in event["exception"]["values"] for frame in value["stacktrace"]["frames"])
    serialized = json.dumps(event)
    for secret in (EMAIL, PASSCODE, CREDENTIAL, JOURNAL_TEXT):
        assert secret not in serialized


@pytest.mark.asyncio
async def test_nested_errors_keep_types_and_safe_text_without_secrets(api: Api) -> None:
    error = RuntimeError(f"sync failed for {EMAIL}")
    error.__cause__ = ValueError(f"upstream refused code {PASSCODE}, password={CREDENTIAL}")
    error.__cause__.__cause__ = ConnectionError(f"dial postgresql://rooted:{CREDENTIAL}@db.internal:5432/rooted timed out")

    event = await api.fail_with(error)

    assert _exceptions(event) == {
        "RuntimeError": "sync failed for [Filtered]",
        "ValueError": "upstream refused code [Filtered], password=[Filtered]",
        "ConnectionError": "dial postgresql://[Filtered]@db.internal:5432/rooted timed out",
    }


@pytest.mark.asyncio
async def test_errors_that_quote_stored_values_keep_only_their_types(api: Api) -> None:
    database_error = IntegrityError("INSERT INTO diary (content) VALUES ($1)", (JOURNAL_TEXT,), Exception("duplicate key"))
    error = RuntimeError(f"could not save: {database_error}")
    error.__cause__ = database_error

    event = await api.fail_with(error)

    assert set(_exceptions(event)) == {"RuntimeError", "IntegrityError"}
    assert JOURNAL_TEXT not in json.dumps(event)


def define_in_journal_code(source: str, **names: Any) -> dict[str, Any]:
    """Run `source` as if it were part of a journal module, with the private text available as `TEXT`."""
    scope: dict[str, Any] = {"__name__": "portal.application.journal.diary_service", "TEXT": JOURNAL_TEXT, **names}
    importlib.import_module(scope["__name__"])  # The policy matches module names, so a rename must fail here.
    exec(source, scope)  # noqa: S102
    return scope


@pytest.mark.asyncio
async def test_errors_raised_by_journal_code_keep_only_their_types(api: Api) -> None:
    scope = define_in_journal_code("async def save_diary():\n    raise RuntimeError(f'cannot index {TEXT}')")

    response = await api.client.post(api.route("/v1/_diary", scope["save_diary"]))

    assert response.status_code == 500
    (event,) = api.transport.errors
    assert set(_exceptions(event)) == {"RuntimeError"}
    assert JOURNAL_TEXT not in json.dumps(event)


@pytest.mark.asyncio
async def test_invitation_token_in_the_path_is_removed(api: Api) -> None:
    async def failing(token: str) -> None:
        raise RuntimeError("storage down")

    api.route("/v1/_x/fellowship-invitations/{token}", failing)
    await api.client.post(f"/api/v1/_x/fellowship-invitations/{INVITATION_TOKEN}")

    (event,) = api.transport.errors
    assert INVITATION_TOKEN not in json.dumps(event)


def test_the_same_policy_scrubs_a_trace_payload() -> None:
    trace: dict[str, Any] = {
        "type": "transaction",
        "event_id": "0" * 32,
        "transaction": "/api/v1/auth/otp",
        "start_timestamp": "2026-12-15T01:02:03.482913Z",
        "contexts": {"trace": {"trace_id": "a" * 32, "span_id": "b" * 16, "op": "http.server", "data": {"http.query": f"q={CREDENTIAL}"}}},
        "request": {"method": "POST", "url": "http://testserver/api/v1/auth/otp", "data": {"email": EMAIL, "code": PASSCODE}},
        "spans": [
            {"span_id": "c" * 16, "op": "db", "description": "SELECT id FROM app.user WHERE email = $1", "data": {"db.params": [EMAIL]}},
            {"span_id": "d" * 16, "op": "db.redis", "description": f"GET 'otp:{EMAIL}'", "data": {"access_token": CREDENTIAL}},
            {"span_id": "e" * 16, "op": "AppAuthService.request_otp", "data": {"Exception": f"code {PASSCODE} rejected", "code.function": "request_otp"}},
            {
                "span_id": "f" * 16,
                "op": "http.client",
                "description": f"GET https://api.example.com/v1?key={CREDENTIAL}",
                "data": {"http.response.status_code": 503},
            },
            {
                "span_id": "1" * 16,
                "op": "DiaryService.create",
                "data": {"Exception": JOURNAL_TEXT, "code.namespace": "portal.application.journal.diary_service"},
            },
            {"span_id": "2" * 16, "op": "UserService.save", "data": {"Exception": f"failed [SQL: INSERT] [parameters: ('{JOURNAL_TEXT}',)]"}},
        ],
    }

    scrubbed = scrub_event(trace)

    serialized = json.dumps(scrubbed)
    for secret in (EMAIL, PASSCODE, CREDENTIAL, JOURNAL_TEXT):
        # The timestamp's microseconds equal the passcode on purpose: protocol fields stay intact.
        assert secret not in serialized.replace(trace["start_timestamp"], "")
    assert scrubbed["start_timestamp"] == "2026-12-15T01:02:03.482913Z"
    assert scrubbed["contexts"]["trace"]["trace_id"] == "a" * 32
    assert scrubbed["spans"][0]["description"] == "SELECT id FROM app.user WHERE email = $1"
    assert scrubbed["spans"][2]["data"] == {"Exception": "code [Filtered] rejected", "code.function": "request_otp"}
    assert scrubbed["spans"][3]["data"] == {"http.response.status_code": 503}
