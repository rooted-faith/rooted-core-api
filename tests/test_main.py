"""Error reporting boundary: what leaves the process when something raises. No live Sentry calls."""

import pytest
import sentry_sdk

from tests.fixtures.sentry import CapturingTransport, start_sentry


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch):
    yield start_sentry(monkeypatch, integrations=[], default_integrations=False, auto_enabling_integrations=False)
    sentry_sdk.init()


def test_error_reports_never_contain_local_variables(transport: CapturingTransport) -> None:
    try:
        test_passcode = "".join(["482", "913"])
        raise ConnectionError("storage down")
    except ConnectionError as error:
        sentry_sdk.capture_exception(error)

    assert any("storage down" in payload for payload in transport.payloads)
    assert all(test_passcode not in payload for payload in transport.payloads)


def test_error_reports_mask_the_submitted_code_and_still_mask_passwords(transport: CapturingTransport) -> None:
    sentry_sdk.capture_event({"message": "failed", "request": {"data": {"email": "a@example.com", "code": "482913", "password": "hunter2"}}})

    assert any("failed" in payload for payload in transport.payloads)
    assert all("482913" not in payload and "hunter2" not in payload for payload in transport.payloads)
