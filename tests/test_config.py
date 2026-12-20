"""Settings read from the environment."""

import pytest
from pydantic import ValidationError

from portal.config import Configuration


@pytest.mark.parametrize("value", ["enforced", "compatible", "enforce", ""])
def test_a_leftover_enforcement_variable_neither_fails_startup_nor_configures_anything(monkeypatch, value):
    """App support enforcement moved to system settings (ROO-183)."""
    monkeypatch.setenv("APP_SUPPORT_ENFORCEMENT", value)

    configuration = Configuration()

    assert not hasattr(configuration, "APP_SUPPORT_ENFORCEMENT")


def test_reporting_is_off_and_nothing_is_sampled_or_propagated_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SENTRY_URL", "SENTRY_TRACES_SAMPLE_RATE", "SENTRY_TRACE_PROPAGATION_ORIGINS"):
        monkeypatch.delenv(name, raising=False)

    configuration = Configuration()

    assert not configuration.SENTRY_URL
    assert configuration.SENTRY_TRACES_SAMPLE_RATE == 0.0
    assert configuration.sentry_trace_propagation_origins == []


def test_each_environment_sets_its_own_sampling_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.25")

    assert Configuration().SENTRY_TRACES_SAMPLE_RATE == 0.25


@pytest.mark.parametrize("value", ["-0.1", "1.5", "25%"])
def test_an_invalid_sampling_rate_stops_startup(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", value)

    with pytest.raises(ValueError, match="SENTRY_TRACES_SAMPLE_RATE"):
        Configuration()


@pytest.mark.parametrize("env", ["", "staging", "STG", "stg:prod", "*", " prod "])
def test_invalid_environment_fails_at_startup(monkeypatch, env):
    monkeypatch.setenv("ENV", env)
    with pytest.raises(ValidationError, match="ENV"):
        Configuration()
