"""
Health check probes (/healthz and sub-app /healthz) stay off CoreRequestMiddleware so platform
probes do not log missing trusted-IP warnings or open unnecessary database sessions.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from dependency_injector import providers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from portal.apps import get_public_application
from portal.config import settings
from portal.container import Container
from portal.libs.contexts.request_context import get_request_context
from portal.middlewares.core_request import CoreRequestMiddleware


class _RecordingSession:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def close(self) -> None:
        return None


class _RecordingDb:
    def __init__(self) -> None:
        self.opened = 0

    def __call__(self) -> _RecordingSession:
        self.opened += 1
        return _RecordingSession()


class _RecordingLocaleService:
    def __init__(self) -> None:
        self.calls = 0

    async def get_locale_snapshot(self) -> dict[str, Any]:
        self.calls += 1
        return {"active_locales": ["en"], "default_locale": "en", "normalized_map": {"en": "en"}, "normalized_id_map": {}}

    async def get_locale_codes_by_language(self, language_code: str) -> list[str]:
        return ["en"]


class _AllowAllAppSupportService:
    async def check_request(self, *, platform: str | None, build: str | None) -> None:
        return None


def _make_client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app, client=("10.209.0.5", 44321)), base_url="http://testserver")


def _make_public_app() -> tuple[FastAPI, _RecordingDb, _RecordingLocaleService]:
    db = _RecordingDb()
    locale_service = _RecordingLocaleService()
    container = Container()
    container.db_session.override(providers.Callable(db))
    container.locale_service.override(providers.Object(locale_service))
    container.app_support_service.override(providers.Object(_AllowAllAppSupportService()))
    return get_public_application(container), db, locale_service


def _mount_ip_probe(app: FastAPI, mount_path: str, route_path: str) -> None:
    mounted_app = next(route.app for route in app.routes if getattr(route, "path", None) == mount_path)

    @mounted_app.get(route_path)
    async def probe_ip():
        ctx = get_request_context()
        return {"ip": ctx.ip if ctx else None}


@pytest.mark.asyncio
async def test_public_healthz_is_quiet_and_opens_no_db_session(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    app, db, locale_service = _make_public_app()

    with caplog.at_level(logging.WARNING, logger="portal.libs.client_ip"):
        async with _make_client(app) as client:
            response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"message": "ok"}
    assert caplog.records == []
    assert db.opened == 0
    assert locale_service.calls == 0


@pytest.mark.asyncio
async def test_api_healthz_is_quiet_and_opens_no_db_session(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    app, db, locale_service = _make_public_app()

    # /api/healthz is not mounted on api_router (404), but CoreRequestMiddleware still short-circuits it.
    with caplog.at_level(logging.WARNING, logger="portal.libs.client_ip"):
        async with _make_client(app) as client:
            response = await client.get("/api/healthz")

    assert response.status_code == 404
    assert caplog.records == []
    assert db.opened == 0
    assert locale_service.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/healthz", "/api/healthz/"])
async def test_mounted_subapp_healthz_returns_200_quietly_without_opening_db_session(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, path: str
):
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    db = _RecordingDb()
    locale_service = _RecordingLocaleService()
    container = Container()
    container.db_session.override(providers.Callable(db))
    container.locale_service.override(providers.Object(locale_service))

    root = FastAPI()
    sub = FastAPI()
    sub.container = container
    sub.add_middleware(CoreRequestMiddleware)

    @sub.get("/healthz")
    async def sub_healthz():
        return {"message": "ok"}

    root.mount("/api", sub)

    with caplog.at_level(logging.WARNING, logger="portal.libs.client_ip"):
        async with _make_client(root) as client:
            response = await client.get(path, follow_redirects=False)

    assert response.status_code in (200, 307)
    assert caplog.records == []
    assert db.opened == 0
    assert locale_service.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mount_path", "route_path", "request_path"), [("/api", "/v1/_probe-ip", "/api/v1/_probe-ip"), ("/admin", "/api/v1/_probe-ip", "/admin/api/v1/_probe-ip")]
)
async def test_non_health_subapp_request_missing_trusted_header_still_warns_and_opens_one_session(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, mount_path: str, route_path: str, request_path: str
):
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    app, db, locale_service = _make_public_app()
    _mount_ip_probe(app, mount_path, route_path)

    with caplog.at_level(logging.WARNING, logger="portal.libs.client_ip"):
        async with _make_client(app) as client:
            response = await client.get(request_path)

    assert response.status_code == 200
    assert response.json() == {"ip": "10.209.0.5"}
    assert len(caplog.records) == 1
    assert "CF-Connecting-IP" in caplog.text
    assert "missing" in caplog.text.lower()
    assert db.opened == 1
    assert locale_service.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mount_path", "route_path", "request_path"), [("/api", "/v1/_probe-ip", "/api/v1/_probe-ip"), ("/admin", "/api/v1/_probe-ip", "/admin/api/v1/_probe-ip")]
)
async def test_non_health_subapp_request_with_trusted_header_uses_header_ip_without_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, mount_path: str, route_path: str, request_path: str
):
    monkeypatch.setattr(settings, "TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    app, db, locale_service = _make_public_app()
    _mount_ip_probe(app, mount_path, route_path)

    with caplog.at_level(logging.WARNING, logger="portal.libs.client_ip"):
        async with _make_client(app) as client:
            response = await client.get(request_path, headers={"CF-Connecting-IP": "198.51.100.7"})

    assert response.status_code == 200
    assert response.json() == {"ip": "198.51.100.7"}
    assert caplog.records == []
    assert db.opened == 1
    assert locale_service.calls == 1
