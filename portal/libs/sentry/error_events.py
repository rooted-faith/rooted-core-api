"""
Choose which captured errors become Sentry events, and scrub the ones that do.
"""

from collections.abc import Iterator
from typing import Any

from starlette import status
from starlette.exceptions import HTTPException

from portal.domain.auth.ports import OtpDeliveryError
from portal.libs.sentry.scrubbing import scrub_event

_REPORTED_MARK = "_sentry_reported"


def before_send_error(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """
    Report unexpected exceptions, plus the handled failures an operator must act on.

    The SDK also captures every handled 5xx response and every error log. A handled 500 is an
    unexpected exception that a service converted, so it is reported. Of the other handled
    responses, only an OTP delivery failure is, recognized by its domain cause. A log record is
    reported only when it carries an exception, since plain error logs include expected outcomes
    such as a rejected access token.
    """
    error = (hint.get("exc_info") or (None, None, None))[1]
    if error is None:
        return None if "log_record" in hint else scrub_event(event)

    causes = list(_cause_chain(error))
    if any(isinstance(cause, OtpDeliveryError) for cause in causes):
        event.setdefault("tags", {})["failure"] = "otp_delivery"
    elif isinstance(error, HTTPException) and error.status_code != status.HTTP_500_INTERNAL_SERVER_ERROR:
        return None

    # The SDK deduplicates per async context, so an error logged inside a middleware's child task and
    # then re-raised or wrapped would be sent twice. Mark the wrapper too: middleware may clear its cause.
    already_reported = any(_REPORTED_MARK in cause.__dict__ for cause in causes)
    error.__dict__[_REPORTED_MARK] = True
    if already_reported:
        return None
    return scrub_event(event)


def _cause_chain(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__
