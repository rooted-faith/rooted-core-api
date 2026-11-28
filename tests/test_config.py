"""App support enforcement moved to system settings (ROO-183): a leftover APP_SUPPORT_ENFORCEMENT is ignored."""

import pytest

from portal.config import Configuration


@pytest.mark.parametrize("value", ["enforced", "compatible", "enforce", ""])
def test_a_leftover_enforcement_variable_neither_fails_startup_nor_configures_anything(monkeypatch, value):
    monkeypatch.setenv("APP_SUPPORT_ENFORCEMENT", value)

    configuration = Configuration()

    assert not hasattr(configuration, "APP_SUPPORT_ENFORCEMENT")
