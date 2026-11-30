"""Member Users API contract tests."""

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError

from portal.routers.apis.v1.user import router
from portal.serializers.apis.v1.user import UpdateMemberPreferences


def test_preferences_routes_are_available() -> None:
    routes = [route for route in router.routes if isinstance(route, APIRoute)]

    assert any(route.path == "/me" and "GET" in route.methods for route in routes)
    assert any(route.path == "/me" and "PATCH" in route.methods for route in routes)


def test_member_user_routes_expose_preferences_and_account_deletion() -> None:
    routes = [route for route in router.routes if isinstance(route, APIRoute)]

    assert {(route.path, frozenset(route.methods)) for route in routes} == {
        ("/me", frozenset({"GET"})),
        ("/me", frozenset({"PATCH"})),
        ("/me", frozenset({"DELETE"})),
        ("/me/deletion-impact", frozenset({"GET"})),
    }
    [deletion] = [route for route in routes if "DELETE" in route.methods]
    assert deletion.status_code == 204


def test_update_preferences_rejects_invalid_week_start() -> None:
    with pytest.raises(ValidationError):
        UpdateMemberPreferences(week_start="tuesday")

    with pytest.raises(ValidationError):
        UpdateMemberPreferences(week_start=None)


def test_update_preferences_rejects_a_null_bible_version() -> None:
    with pytest.raises(ValidationError):
        UpdateMemberPreferences(bible_version=None)
