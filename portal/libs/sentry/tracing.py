"""
Choose which requests are traced, and which destinations may receive trace headers.
"""

import re
from collections.abc import Callable, Iterable
from typing import Any

_PUBLIC_HEALTH_PATH = "/healthz"
_ORIGIN = re.compile(r"https?://[a-z0-9.-]*[a-z0-9](?::\d+)?")


def build_traces_sampler(sample_rate: float) -> Callable[[dict[str, Any]], float]:
    """
    Sample every request at `sample_rate`, except public health checks.

    The caller's own sampling decision is ignored: it arrives in a header of a public API, where
    anyone could use it to spend the span quota.
    """

    def sample(context: dict[str, Any]) -> float:
        path = (context.get("asgi_scope") or {}).get("path") or ""
        return 0.0 if path.rstrip("/") == _PUBLIC_HEALTH_PATH else sample_rate

    return sample


def trace_propagation_targets(origins: Iterable[str]) -> list[str]:
    """Match whole origins: the SDK searches for a target anywhere in the URL, including its query string."""
    targets = []
    for origin in origins:
        normalized = origin.rstrip("/").lower()
        if not _ORIGIN.fullmatch(normalized):
            raise ValueError(f"SENTRY_TRACE_PROPAGATION_ORIGINS must list origins such as https://api.example.com, got {origin!r}")
        targets.append(rf"^{re.escape(normalized)}(?:[/?#]|$)")
    return targets
