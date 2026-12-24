"""
Scrubbing policy for serialized Sentry payloads, shared by error and trace events.

Runs after the SDK has serialized an event, so it only sees plain dicts, lists, and strings. Text
that cannot be recognized by shape (journal content, request bodies) is removed by where it comes
from; emails, passcodes, and credentials are also masked wherever they appear in remaining text.
"""

import re
import traceback
from collections.abc import Iterable, Iterator
from typing import Any

from sentry_sdk.consts import SPANDATA
from sentry_sdk.scrubber import DEFAULT_DENYLIST, DEFAULT_PII_DENYLIST
from sentry_sdk.utils import safe_str

FILTERED = "[Filtered]"
WITHHELD_MESSAGE = "Message withheld: it may contain private data"

# Sentry needs these intact: identifiers, times, and package versions. Frames hold only our source
# code once local variables are gone, so masking would garble them without protecting anything.
_VERBATIM_KEYS = frozenset(
    {
        "environment",
        "event_id",
        "level",
        "modules",
        "parent_span_id",
        "platform",
        "release",
        "sample_rand",
        "sdk",
        "server_name",
        "span_id",
        "stacktrace",
        "start_timestamp",
        "timestamp",
        "trace_id",
        "type",
    }
)

SENSITIVE_KEYS = frozenset({key.lower() for key in [*DEFAULT_DENYLIST, *DEFAULT_PII_DENYLIST]} | {"code", "otp", "email", "params", "body", "vars"})
_SENSITIVE_KEY_PARTS = re.compile(
    r"passw|passcode|secret|token|credential|authorization|cookie|api[_-]?key|(?:http|url)\.(?:query|fragment)|\.(?:body|params|parameters?)(?:\.|$)",
    re.IGNORECASE,
)

_HEADERS_KEPT = frozenset({"host", "user-agent", "accept-language", "content-type", "content-length", "x-app-platform", "x-app-build", "x-timezone"})

# Their messages quote bound parameters, rejected input, or row values.
_VALUE_QUOTING_MODULES = ("sqlalchemy", "asyncpg", "pydantic", "pydantic_core", "fastapi.exceptions", "portal.exceptions.validation_errors")
# Code that handles content behind the Privacy wall, shared inside a Fellowship, or sent as private App feedback.
_PRIVATE_CONTENT_MODULE = re.compile(r"^portal\..*(?:journal|devotion|fellowship|feedback)")
# Where `sentry_tracer` records the text of an error raised inside a span.
_SPAN_ERROR_KEY = "Exception"

# Every repetition is bounded or anchored: these run on the event loop over text an End user may control.
_TEXT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(://)[^/\s@]{1,512}@"), rf"\1{FILTERED}@"),
    (re.compile(r"(https?://[^\s?#'\"]{1,2048})[?#][^\s'\"]*", re.IGNORECASE), r"\1"),
    (re.compile(r"(/fellowship-invitations/)[^/\s?#'\"{]+"), rf"\1{FILTERED}"),
    (re.compile(r"\b(bearer|basic)\s{1,8}[\w.~+/=-]{8,}", re.IGNORECASE), rf"\1 {FILTERED}"),
    # These headers hold several words or pairs, so the rest of the line goes.
    (re.compile(r"((?:authorization|cookie)[\\\"']{0,4}\s{0,8}[:=]\s{0,8})[^\r\n]+", re.IGNORECASE), rf"\1{FILTERED}"),
    # key=value, key: value, key 'value', and JSON, including JSON embedded in a string.
    (
        re.compile(
            r"((?:passw(?:or)?d|passcode|secret|token|credentials?|api[_-]?key)\w{0,32}[\\\"']{0,4}(?:\s{0,8}[:=]\s{0,8}|\s{1,8}(?=[\"'])))"
            r"(?!\[Filtered\])(?:\\\".*?\\\"|\"[^\"]*\"|'[^']*'|[^\s,;&]+)",
            re.IGNORECASE,
        ),
        rf"\1{FILTERED}",
    ),
    # SQLAlchemy appends the bound values, and PostgreSQL quotes the conflicting ones.
    (re.compile(r"(\[parameters: |DETAIL: )[^\r\n]+"), rf"\1{FILTERED}"),
    (re.compile(r"[^\s@<>\"(),:;=\[\]{}]{1,64}(?:@|%40)[\w-]{1,63}(?:\.[\w-]{1,63})+", re.IGNORECASE), FILTERED),
    (re.compile(r"(?<![\w-])eyJ[\w-]+\.[\w-]+(?:\.[\w-]*)*"), FILTERED),
    (re.compile(r"(?<![\w-])(?:re|whsec)_[\w+/=]{16,}"), FILTERED),
    # Opaque tokens and digests: longer than a UUID, and not a plain identifier.
    (re.compile(r"(?<![\w-])(?=[\w-]*\d)[\w-]{40,}"), FILTERED),
    (re.compile(r"(?<![0-9A-Za-z])\d{6}(?![0-9A-Za-z])"), FILTERED),
)


def scrub_text(text: str) -> str:
    """Mask emails, passcodes, and credentials in free text, leaving the rest readable."""
    for pattern, replacement in _TEXT_RULES:
        text = pattern.sub(replacement, text)
    return text


def safe_exception_text(error: BaseException) -> str:
    """
    The text of an error for a span, or a fixed summary when it may quote private content.

    Callers count too: private code may have passed its content to the function that failed.
    """
    chain = list(_exception_chain(error))
    frames = [*traceback.walk_stack(None), *(entry for link in chain for entry in traceback.walk_tb(link.__traceback__))]
    if _may_quote_private_content((type(link).__module__ for link in chain), (frame.f_globals.get("__name__") for frame, _line in frames)):
        return WITHHELD_MESSAGE
    return safe_str(error)


def _exception_chain(error: BaseException) -> Iterator[BaseException]:
    """The error and everything behind it, even a suppressed context, whose text it may still repeat."""
    seen: set[int] = set()
    pending: list[BaseException | None] = [error]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending += [current.__cause__, current.__context__]
        if isinstance(current, BaseExceptionGroup):
            pending += current.exceptions


def scrub_event(event: dict[str, Any]) -> dict[str, Any]:
    """Scrub one serialized error or transaction event in place and return it."""
    # SDK annotations mirror the original structure, including parts removed below.
    event.pop("_meta", None)
    # Arbitrary values, including the `extra=` fields of log records.
    event.pop("extra", None)
    if "exception" in event:
        # A log message that accompanies an exception usually repeats its text.
        event.pop("logentry", None)
    if "request" in event:
        event["request"] = _scrub_request(event["request"])
    if "user" in event:
        event["user"] = {key: value for key, value in (event["user"] or {}).items() if key == "id"}
    for breadcrumb in _values(event, "breadcrumbs"):
        if breadcrumb.get("type") == "log":
            # LogRoute logs request and response bodies, which no pattern can recognize.
            breadcrumb.pop("message", None)
            breadcrumb.pop("data", None)

    for frame in _frames(event):
        frame.pop("vars", None)
    exceptions = _values(event, "exception")
    if _may_quote_private_content((exception.get("module") for exception in exceptions), (frame.get("module") for frame in _frames(event))):
        for exception in exceptions:
            exception["value"] = WITHHELD_MESSAGE
    for span in event.get("spans") or []:
        data = span.get("data") or {}
        if _SPAN_ERROR_KEY in data and _PRIVATE_CONTENT_MODULE.search(data.get(SPANDATA.CODE_NAMESPACE) or ""):
            data[_SPAN_ERROR_KEY] = WITHHELD_MESSAGE
    return _scrub(event)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _VERBATIM_KEYS:
                continue
            value[key] = FILTERED if _is_sensitive_key(key) else _scrub(item)
    return value


def _is_sensitive_key(key: str) -> bool:
    return key.lower() in SENSITIVE_KEYS or _SENSITIVE_KEY_PARTS.search(key) is not None


def _scrub_request(request: dict[str, Any]) -> dict[str, Any]:
    """Keep what identifies the request; its body, query string, cookies, and other headers are dropped."""
    kept = {key: request[key] for key in ("method", "url") if request.get(key)}
    kept["headers"] = {name: value for name, value in (request.get("headers") or {}).items() if name.lower() in _HEADERS_KEPT}
    return kept


def _may_quote_private_content(error_modules: Iterable[str | None], frame_modules: Iterable[str | None]) -> bool:
    """One such error taints the whole chain: wrappers commonly repeat the text of their cause."""
    quotes_values = any((module or "").startswith(_VALUE_QUOTING_MODULES) for module in error_modules)
    return quotes_values or any(_PRIVATE_CONTENT_MODULE.search(module or "") for module in frame_modules)


def _values(event: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return (event.get(key) or {}).get("values") or []


def _frames(event: dict[str, Any]) -> list[dict[str, Any]]:
    owners = [*_values(event, "exception"), *_values(event, "threads")]
    return [frame for owner in owners for frame in (owner.get("stacktrace") or {}).get("frames") or []]
