"""Support feedback through the mounted Admin API and request authorization."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from dependency_injector import providers
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.routing import Mount

from portal.apps import get_public_application
from portal.container import Container
from portal.libs.database import Session
from portal.libs.logger import logger
from tests.fixtures.r2_storage import r2 as r2
from tests.fixtures.rolled_back_db import rolled_back_db_session
from tests.routers.apis.v1.test_app_support import (
    ADMIN,
    ADMIN_ID,
    VALID_TOKEN,
    _RecordingDb,
    _StubJwtProvider,
    _StubLocaleService,
    _StubPermissionChecker,
    _StubUserReadService,
)

QUEUE = "/admin/api/v1/support/feedback"
READ = "support:feedback:read"
UPDATE = "support:feedback:update"


def admin_client(permissions: _StubPermissionChecker, session: Session | None = None) -> AsyncClient:
    container = Container()
    container.db_session.override(providers.Callable(_RecordingDb()))
    if session is not None:
        container.core.request_session.override(providers.Object(session))
    container.locale_service.override(providers.Object(_StubLocaleService()))
    container.jwt_provider.override(providers.Object(_StubJwtProvider()))
    container.user_read_service.override(providers.Object(_StubUserReadService()))
    container.permission_checker.override(providers.Object(permissions))
    return AsyncClient(transport=ASGITransport(app=get_public_application(container)), base_url="http://testserver")


@pytest.mark.asyncio
async def test_queue_needs_feedback_read_even_with_general_file_access() -> None:
    permissions = _StubPermissionChecker()
    async with admin_client(permissions) as client:
        assert (await client.get(QUEUE)).status_code == 401
        assert (await client.get(QUEUE, headers={"Authorization": f"Bearer {VALID_TOKEN}"})).status_code == 401
        permissions.granted.update({"content:file:read", UPDATE, "support:feedback:create", "support:feedback:delete"})
        assert (await client.get(QUEUE, headers=ADMIN)).status_code == 403


async def submit(session: Session, content: str, *, category="problem", status="new", name=None, email=None):
    feedback_id = uuid4()
    await session.execute(
        """
        INSERT INTO app.feedback
          (id, category, content, email, user_id, user_name, app_version, build_number, platform,
           os_version, device_model, locale, status, created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6, '1.2.0', '128', 'ios', '18', 'iPhone', 'zh-TW', $7, $8, $8)
        """,
        feedback_id,
        category,
        content,
        email,
        uuid4() if name else None,
        name,
        status,
        datetime.now(UTC),
    )
    return feedback_id


@pytest.mark.asyncio
async def test_search_filters_before_counting_and_pages_newest_first(rolled_back_db_session: Session) -> None:
    session = rolled_back_db_session
    term = uuid4().hex
    first = await submit(session, "Screen " + term.upper())
    newest = await submit(session, "Blank", name=term)
    await submit(session, term, category="other")
    await submit(session, term, status="resolved")
    await submit(session, "Unrelated")
    permissions = _StubPermissionChecker()
    permissions.granted.add(READ)
    async with admin_client(permissions, session) as client:
        filters = {"keyword": term, "category": "problem", "status": "new", "page_size": 1}
        for page, expected in enumerate([newest, first]):
            response = await client.get(QUEUE, headers=ADMIN, params={**filters, "page": page})
            assert response.status_code == 200
            data = response.json()
            assert (data["page"], data["pageSize"], data["total"], data["totalPages"]) == (page, 1, 2, 2)
            assert [item["id"] for item in data["items"]] == [str(expected)]
            assert "attachments" not in data["items"][0]
        for bad in ({"category": "unknown"}, {"status": "pending"}, {"page_size": 0}, {"page": -1}):
            assert (await client.get(QUEUE, headers=ADMIN, params=bad)).status_code == 422


async def attach(session, feedback_id, sequence, *, resource="feedback", purpose="feedback", status=1, prefix="reports"):
    file_id = uuid4()
    await session.execute(
        """
        INSERT INTO content.file
            (id, original_name, key, storage, bucket, region, content_type, status, version, purpose, source, is_public, created_by, updated_by)
        VALUES ($1, 'image.png', $2, 'r2', 'rooted-stg', 'auto', 'image/png', $3, 1, $4, 1, false, 'app', 'app')
        """,
        file_id,
        f"{prefix}/{file_id}.png",
        status,
        purpose,
    )
    if resource:
        await session.execute(
            "INSERT INTO content.file_association (file_id, resource_id, resource_name, sequence) VALUES ($1,$2,$3,$4)",
            file_id,
            feedback_id,
            resource,
            sequence,
        )
    return file_id


@pytest.mark.asyncio
async def test_only_readers_get_snapshots_and_ordered_private_urls_for_this_submission(rolled_back_db_session: Session, r2) -> None:
    session = rolled_back_db_session
    target = await submit(session, "Missing verse", name="Original")
    other = await submit(session, "Guest")
    second = await attach(session, target, 1)
    first = await attach(session, target, 0)
    await attach(session, other, 0)
    await attach(session, target, 2, resource=None)
    await attach(session, target, 2, resource="devotion")
    await attach(session, target, 2, purpose="general")
    await attach(session, target, 2, status=5)
    permissions = _StubPermissionChecker()
    url = f"{QUEUE}/{target}"
    async with admin_client(permissions, session) as client:
        permissions.granted.add("content:file:read")
        assert (await client.get(url, headers=ADMIN)).status_code == 403
        permissions.granted = {READ}
        response = await client.get(url, headers=ADMIN)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        data = response.json()
        assert data["userId"] and data["userName"] == "Original" and data["email"] is None
        assert (data["appVersion"], data["buildNumber"], data["platform"], data["osVersion"], data["deviceModel"], data["locale"]) == (
            "1.2.0",
            "128",
            "ios",
            "18",
            "iPhone",
            "zh-TW",
        )
        assert data["content"] == "Missing verse" and data["updatedBy"] is None and data["internalNote"] is None
        urls = [urlsplit(item["signedUrl"]) for item in data["attachments"]]
        assert [url.path for url in urls] == [f"/rooted-stg/reports/{first}.png", f"/rooted-stg/reports/{second}.png"]
        for signed in urls:
            query = parse_qs(signed.query)
            assert query["X-Amz-Signature"] and query["X-Amz-Expires"] == ["300"]
        assert (await client.get(f"{QUEUE}/{uuid4()}", headers=ADMIN)).status_code == 404


@pytest.mark.asyncio
async def test_update_only_edits_supplied_fields_and_records_the_acting_admin(rolled_back_db_session: Session) -> None:
    session = rolled_back_db_session
    feedback_id = await submit(session, "Guest")
    url = f"{QUEUE}/{feedback_id}"
    permissions = _StubPermissionChecker()
    async with admin_client(permissions, session) as client:
        permissions.granted.add(READ)
        assert (await client.patch(url, headers=ADMIN, json={"status": "closed"})).status_code == 403
        before = (await client.get(url, headers=ADMIN)).json()
        assert before["status"] == "new" and before["userId"] is None and before["userName"] is None
        permissions.granted = {UPDATE}
        changes = {"status": "in_progress", "internal_note": "Reproduced"}
        edited = await client.patch(url, headers=ADMIN, json=changes)
        assert edited.status_code == 204 and not edited.content
        assert (await client.get(url, headers=ADMIN)).status_code == 403

        permissions.granted.add(READ)
        after = (await client.get(url, headers=ADMIN)).json()
        assert (after["status"], after["internalNote"], after["updatedBy"]) == ("in_progress", "Reproduced", str(ADMIN_ID))
        assert datetime.fromisoformat(after["updatedAt"]) > datetime.fromisoformat(before["updatedAt"])
        for status in ("resolved", "closed", "new"):
            assert (await client.patch(url, headers=ADMIN, json={"status": status})).status_code == 204
            detail = (await client.get(url, headers=ADMIN)).json()
            assert (detail["status"], detail["internalNote"]) == (status, "Reproduced")
        assert (await client.patch(url, headers=ADMIN, json={"internal_note": None})).status_code == 204
        cleared = (await client.get(url, headers=ADMIN)).json()
        assert (cleared["status"], cleared["internalNote"]) == ("new", None)
        for invalid in ({}, {"status": None}, {"status": "pending"}, {"internal_note": "Ok", "updated_by": str(uuid4())}, {"content": "replace"}):
            assert (await client.patch(url, headers=ADMIN, json=invalid)).status_code == 422
        assert (await client.patch(f"{QUEUE}/{uuid4()}", headers=ADMIN, json=changes)).status_code == 404
        permissions.granted.update({"support:feedback:create", "support:feedback:delete"})
        assert (await client.post(QUEUE, headers=ADMIN, json={})).status_code == 405
        assert (await client.delete(url, headers=ADMIN)).status_code == 405


@pytest.mark.asyncio
async def test_ambiguous_file_ownership_and_invalid_storage_keys_cannot_expose_an_image(rolled_back_db_session: Session, r2) -> None:
    session = rolled_back_db_session
    target = await submit(session, "Private")
    other = await submit(session, "Another submission")
    shared = await attach(session, other, 0)
    await session.execute("INSERT INTO content.file_association (file_id, resource_id, resource_name, sequence) VALUES ($1, $2, 'feedback', 0)", shared, target)
    await attach(session, target, 1, prefix="media")
    permissions = _StubPermissionChecker()
    permissions.granted.add(READ)
    async with admin_client(permissions, session) as client:
        response = await client.get(f"{QUEUE}/{target}", headers=ADMIN)
        assert response.status_code == 200
        assert response.json()["attachments"] == [{"signedUrl": None}]


@pytest.mark.asyncio
async def test_route_logs_omit_search_terms_notes_contact_details_and_signed_urls(rolled_back_db_session: Session, r2, mocker) -> None:
    session = rolled_back_db_session
    target = await submit(session, "Private submission", email="contact@example.com")
    await attach(session, target, 0)
    permissions = _StubPermissionChecker()
    permissions.granted.update({READ, UPDATE})
    info = mocker.spy(logger, "info")
    async with admin_client(permissions, session) as client:
        assert (await client.get(QUEUE, headers=ADMIN, params={"keyword": "private search"})).status_code == 200
        assert (await client.patch(f"{QUEUE}/{target}", headers=ADMIN, json={"internal_note": "Private note"})).status_code == 204
        assert (await client.get(f"{QUEUE}/{target}", headers=ADMIN)).status_code == 200
    logged = str(info.call_args_list)
    assert QUEUE in logged
    for value in ("private search", "Private submission", "contact@example.com", "Private note", "X-Amz-Signature"):
        assert value not in logged


def test_openapi_requires_at_least_one_change_and_a_non_null_status_when_present() -> None:
    app = get_public_application(Container())
    admin = next(route.app for route in app.routes if isinstance(route, Mount) and route.path == "/admin")
    assert isinstance(admin, FastAPI)
    schema = admin.openapi()
    patch = schema["paths"]["/api/v1/support/feedback/{feedback_id}"]["patch"]
    body = patch["requestBody"]["content"]["application/json"]["schema"]
    changes = schema["components"]["schemas"][body["$ref"].rsplit("/", 1)[1]]
    assert changes["minProperties"] == 1 and changes["additionalProperties"] is False
    assert "status" not in changes.get("required", [])
    assert changes["properties"]["status"]["$ref"].endswith("/FeedbackStatus")
