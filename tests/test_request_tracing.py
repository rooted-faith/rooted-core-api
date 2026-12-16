"""What one API request looks like as a Sentry trace, read from serialized envelopes. No live Sentry calls (ROO-332)."""

import json
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import asyncpg
import httpx
import pytest
import pytest_asyncio
import sentry_sdk
from pydantic import BaseModel
from redis.asyncio import Connection, ConnectionPool, Redis
from sqlalchemy.exc import IntegrityError

from portal.application.auth.app_auth_service import AppAuthService
from portal.application.auth.commands import AppOtpRequestCommand
from portal.infrastructure.mail.otp_mailer import OtpMailer
from portal.libs.decorators.sentry_tracer import distributed_trace
from portal.libs.sentry.scrubbing import WITHHELD_MESSAGE
from tests.application.auth.test_app_auth_service import _build_service
from tests.fixtures.sentry import CapturingTransport, start_sentry
from tests.test_error_reporting import CREDENTIAL, EMAIL, JOURNAL_TEXT, OTP_URL, PASSCODE, Api, define_in_journal_code

APPROVED_ORIGIN = "https://api.rooted.example"
TRACE_HEADERS = {"sentry-trace", "baggage"}


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch):
    """Start the production Sentry setup, with every trace sampled unless the test says otherwise."""

    def _start(**sentry_settings: Any) -> CapturingTransport:
        return start_sentry(monkeypatch, **{"traces_sample_rate": 1.0, **sentry_settings})

    yield _start
    sentry_sdk.init()


@pytest_asyncio.fixture
async def api(start: Callable[..., CapturingTransport]) -> AsyncIterator[Api]:
    api = Api(start())
    async with api.client:
        yield api


class Upstream:
    """An outbound HTTP destination that records the requests it receives."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._respond)

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={})

    async def get(self, url: str) -> None:
        async with httpx.AsyncClient(transport=self.transport) as client:
            await client.get(url)

    def trace_headers(self) -> list[set[str]]:
        return [TRACE_HEADERS & set(request.headers) for request in self.requests]


class OfflineRedisConnection(Connection):
    """The real Redis client with no server behind it."""

    async def connect(self) -> None: ...

    async def disconnect(self, *_args: Any, **_kwargs: Any) -> None: ...

    async def send_command(self, *_args: Any, **_kwargs: Any) -> None: ...

    async def can_read(self) -> bool:
        return False

    async def read_response(self, *_args: Any, **_kwargs: Any) -> None:
        return None


async def _query_offline_postgres(sql: str) -> None:
    """Run `sql` through asyncpg's own `execute`, which the SDK instruments, on a connection with no server behind it."""

    async def answer(_sql: str, _timeout: float | None) -> str:
        return "SELECT 1"

    connection = SimpleNamespace(_check_open=lambda: None, _query_loggers=None, _protocol=SimpleNamespace(query=answer))
    await asyncpg.Connection.execute(connection, sql)


def _only_trace(transport: CapturingTransport) -> dict[str, Any]:
    (trace,) = transport.traces
    return trace


def _span(trace: dict[str, Any], op: str) -> dict[str, Any]:
    (span,) = [span for span in trace["spans"] if span["op"] == op]
    return span


def _ancestors(trace: dict[str, Any], span: dict[str, Any]) -> list[str]:
    """Span ids from the parent of `span` up to the root."""
    parents = {item["span_id"]: item.get("parent_span_id") for item in trace["spans"]}
    chain = [span["parent_span_id"]]
    while chain[-1] in parents:
        chain.append(parents[chain[-1]])
    return chain


@pytest.mark.asyncio
async def test_a_request_trace_holds_the_existing_service_annotation_and_its_outbound_call(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    upstream = Upstream()
    monkeypatch.setattr(api.mailer, "send_otp", OtpMailer(api_key="re_key", sender="Rooted <x@y.z>", transport=upstream.transport).send_otp)

    response = await api.client.post(OTP_URL, json={"email": EMAIL})

    assert response.status_code == 200
    trace = _only_trace(api.transport)
    root = trace["contexts"]["trace"]
    service_span = _span(trace, "AppAuthService.request_otp")
    http_span = _span(trace, "http.client")
    assert root["op"] == "http.server"
    assert {span["trace_id"] for span in trace["spans"]} == {root["trace_id"]}
    assert _ancestors(trace, service_span)[-1] == root["span_id"]
    assert service_span["span_id"] in _ancestors(trace, http_span)
    assert http_span["description"] == "POST https://api.resend.com/emails"
    assert upstream.trace_headers() == [set()]
    assert EMAIL not in json.dumps(api.transport.items)


@pytest.mark.asyncio
async def test_database_redis_and_http_timing_sit_under_the_service_that_caused_them(api: Api) -> None:
    redis = Redis(connection_pool=ConnectionPool(connection_class=OfflineRedisConnection))

    @distributed_trace(op="ExampleService.load")
    async def load() -> None:
        await _query_offline_postgres("SELECT id FROM app.user")
        await redis.get(f"otp:{EMAIL}")
        await Upstream().get(f"https://api.example.com/v1?key={CREDENTIAL}")

    assert (await api.client.post(api.route("/v1/_load", load))).status_code == 200

    trace = _only_trace(api.transport)
    service_span = _span(trace, "ExampleService.load")
    dependencies = {op: _span(trace, op) for op in ("db", "db.redis", "http.client")}
    assert all(service_span["span_id"] in _ancestors(trace, span) for span in dependencies.values())
    assert dependencies["db"]["description"] == "SELECT id FROM app.user"
    assert dependencies["db.redis"]["description"].startswith("GET")
    assert dependencies["http.client"]["description"] == "GET https://api.example.com/v1"
    assert all(secret not in json.dumps(api.transport.items) for secret in (EMAIL, CREDENTIAL))


@pytest.mark.asyncio
async def test_scrubbing_keeps_the_sampling_context_sentry_reads_from_the_envelope(api: Api) -> None:
    await api.client.post(OTP_URL, json={"email": EMAIL})

    (headers,) = api.transport.headers
    assert 0 <= float(headers["trace"]["sample_rand"]) < 1
    assert headers["trace"]["trace_id"] == _only_trace(api.transport)["contexts"]["trace"]["trace_id"]


@pytest.mark.asyncio
async def test_annotated_operations_outside_a_trace_behave_as_before_and_send_nothing(start: Callable[..., CapturingTransport]) -> None:
    transport = start()
    service, *_rest, mailer, _token_store = _build_service()

    @distributed_trace()
    def fails() -> None:
        raise ValueError("as before")

    await AppAuthService.request_otp(service, AppOtpRequestCommand(email=EMAIL))
    with pytest.raises(ValueError, match="as before"):
        fails()

    assert len(mailer.sent) == 1
    assert transport.items == []


@pytest.mark.asyncio
async def test_a_failed_span_keeps_its_exception_type_and_safe_text(api: Api) -> None:
    @distributed_trace(op="ExampleService.load")
    async def load() -> None:
        raise RuntimeError(f"storage down for {EMAIL}, code {PASSCODE}, password={CREDENTIAL}")

    assert (await api.client.post(api.route("/v1/_load", load))).status_code == 500

    data = _span(_only_trace(api.transport), "ExampleService.load")["data"]
    assert data["exception.type"] == "RuntimeError"
    assert data["Exception"] == "storage down for [Filtered], code [Filtered], password=[Filtered]"


def _raise_from_journal_code() -> None:
    define_in_journal_code("def save_diary():\n    raise RuntimeError(f'cannot index {TEXT}')")["save_diary"]()


def _raise_rejected_input() -> None:
    class Entry(BaseModel):
        content: int

    Entry(content=JOURNAL_TEXT)


def _raise_wrapped_database_error() -> None:
    try:
        raise IntegrityError("INSERT INTO diary (content) VALUES ($1)", (JOURNAL_TEXT,), Exception(f"Key (content)=({JOURNAL_TEXT}) exists"))
    except IntegrityError as error:
        raise RuntimeError(f"could not save: {error.orig}") from error


@pytest.mark.parametrize(
    ("fail", "error_type"),
    [(_raise_from_journal_code, "RuntimeError"), (_raise_rejected_input, "ValidationError"), (_raise_wrapped_database_error, "RuntimeError")],
)
@pytest.mark.asyncio
async def test_a_span_around_a_sensitive_failure_keeps_only_its_exception_type(api: Api, fail: Callable[[], None], error_type: str) -> None:
    """The span belongs to an ordinary service: what matters is where the error came from."""

    @distributed_trace(op="ExampleService.load")
    async def load() -> None:
        fail()

    assert (await api.client.post(api.route("/v1/_load", load))).status_code == 500

    data = _span(_only_trace(api.transport), "ExampleService.load")["data"]
    assert (data["exception.type"], data["Exception"]) == (error_type, WITHHELD_MESSAGE)
    assert JOURNAL_TEXT not in json.dumps(api.transport.items)


@pytest.mark.asyncio
async def test_an_error_that_quotes_text_handed_over_by_journal_code_is_withheld_too(api: Api) -> None:
    @distributed_trace(op="ExampleService.send")
    async def send(text: str) -> None:
        raise RuntimeError(f"gateway rejected {text}")

    scope = define_in_journal_code("async def save_diary():\n    await send(TEXT)", send=send)

    assert (await api.client.post(api.route("/v1/_diary", scope["save_diary"]))).status_code == 500

    data = _span(_only_trace(api.transport), "ExampleService.send")["data"]
    assert (data["exception.type"], data["Exception"]) == ("RuntimeError", WITHHELD_MESSAGE)
    assert JOURNAL_TEXT not in json.dumps(api.transport.items)


@pytest.mark.parametrize("origin", ["https://", "api.rooted.example", "https://*.rooted.example", "https://api.rooted.example/v1"])
def test_a_malformed_approved_origin_stops_startup(start: Callable[..., CapturingTransport], origin: str) -> None:
    with pytest.raises(ValueError, match="SENTRY_TRACE_PROPAGATION_ORIGINS"):
        start(trace_origins=origin)


@pytest.mark.asyncio
async def test_trace_headers_reach_only_the_approved_origins(start: Callable[..., CapturingTransport]) -> None:
    start(trace_origins=f" {APPROVED_ORIGIN}/ , https://other.rooted.example")
    upstream = Upstream()

    with sentry_sdk.start_transaction(name="caller"):
        await upstream.get(f"{APPROVED_ORIGIN}/v1/groups?page=1")
        await upstream.get("https://other.rooted.example")
        await upstream.get(f"{APPROVED_ORIGIN}.attacker.example/")
        await upstream.get("https://api-rooted.example/")
        await upstream.get(f"https://attacker.example/?next={APPROVED_ORIGIN}/")

    assert upstream.trace_headers() == [TRACE_HEADERS, TRACE_HEADERS, set(), set(), set()]


@pytest.mark.parametrize("path", ["/healthz", "/healthz/"])
@pytest.mark.asyncio
async def test_the_public_health_endpoint_is_never_traced(api: Api, path: str) -> None:
    response = await api.client.get(path, headers={"sentry-trace": f"{'a' * 32}-{'b' * 16}-1"})

    assert response.status_code in (200, 307)
    assert api.transport.items == []


@pytest.mark.asyncio
async def test_an_unexpected_health_check_error_is_still_reported(api: Api) -> None:
    async def broken() -> None:
        raise RuntimeError("health check broke")

    next(route for route in api.app.routes if getattr(route, "path", None) == "/healthz").dependant.call = broken

    assert (await api.client.get("/healthz")).status_code == 500
    (event,) = api.transport.errors
    assert event["exception"]["values"][-1]["value"] == "health check broke"
    assert api.transport.traces == []


@pytest.mark.asyncio
async def test_a_zero_rate_sends_errors_but_no_trace_even_when_the_caller_asks_for_one(start: Callable[..., CapturingTransport]) -> None:
    api = Api(start(traces_sample_rate=0.0))

    async def failing() -> None:
        raise RuntimeError("storage down")

    async with api.client:
        await api.client.post(api.route("/v1/_failing", failing), headers={"sentry-trace": f"{'a' * 32}-{'b' * 16}-1"})

    assert len(api.transport.errors) == 1
    assert api.transport.traces == []
