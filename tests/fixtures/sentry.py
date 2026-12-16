"""Run the real Sentry setup against an in-memory transport, so tests read what would leave the process."""

import json
from typing import Any

import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from portal import main
from portal.config import settings


class CapturingTransport(Transport):
    def __init__(self):
        super().__init__()
        self.items: list[tuple[str, dict[str, Any]]] = []
        self.headers: list[dict[str, Any]] = []

    def capture_envelope(self, envelope) -> None:
        self.items.extend((item.type, json.loads(item.get_bytes())) for item in envelope.items)
        self.headers.append(envelope.headers)

    @property
    def payloads(self) -> list[str]:
        return [json.dumps(payload) for _item_type, payload in self.items]

    @property
    def errors(self) -> list[dict[str, Any]]:
        return [payload for item_type, payload in self.items if item_type == "event"]

    @property
    def traces(self) -> list[dict[str, Any]]:
        return [payload for item_type, payload in self.items if item_type == "transaction"]


def start_sentry(monkeypatch: pytest.MonkeyPatch, *, traces_sample_rate: float = 0.0, trace_origins: str = "", **overrides: Any) -> CapturingTransport:
    """Call `setup_tracing` with `overrides` on its SDK options. The caller ends with `sentry_sdk.init()`."""
    transport = CapturingTransport()
    real_init = sentry_sdk.init
    with monkeypatch.context() as patch:
        patch.setattr(settings, "SENTRY_URL", "https://public@sentry.invalid/1")
        patch.setattr(settings, "SENTRY_TRACES_SAMPLE_RATE", traces_sample_rate)
        patch.setattr(settings, "SENTRY_TRACE_PROPAGATION_ORIGINS", trace_origins)
        patch.setattr(sentry_sdk, "init", lambda **options: real_init(**{**options, **overrides, "transport": transport}))
        main.setup_tracing()
    return transport
