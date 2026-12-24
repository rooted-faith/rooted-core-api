"""Admin media requests against the real file repository and isolated storage."""

from unittest.mock import Mock

import pytest
import pytest_asyncio
from dependency_injector import providers
from httpx import ASGITransport, AsyncClient

from portal.application.content.file_service import FileService
from portal.apps import get_public_application
from portal.domain.content.ports import FileCachePort
from portal.infrastructure.persistence.repositories.content.file_repository import FileRepository
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401
from tests.routers.apis.v1.test_app_support import ADMIN, _RecordingDb, _StubJwtProvider, _StubLocaleService, _StubPermissionChecker, _StubUserReadService


class MemoryStorage:
    storage_name = "test"
    bucket = "test"
    region = "test"
    cache_signed_urls = True

    def __init__(self, objects, prefix):
        self.objects = objects
        self.blob_prefix = prefix
        self.signed = set()

    async def put_object(self, *, key, body, **kwargs):
        self.objects[key] = body

    async def delete_objects(self, keys):
        for key in keys:
            del self.objects[key]
        return keys

    async def generate_signed_read_url(self, *, key, **kwargs):
        self.signed.add(key)
        return f"https://test.invalid/{key}"


@pytest_asyncio.fixture
async def media(container, rolled_back_db_session):
    db = rolled_back_db_session
    if not await db.fetchval("SELECT 1 FROM information_schema.columns WHERE table_schema='content' AND table_name='file' AND column_name='purpose'"):
        pytest.skip("ROO-373 file purpose migration required")
    storage = MemoryStorage({}, "uploads")
    feedback = MemoryStorage(storage.objects, "feedback")
    cache = Mock(spec=FileCachePort)
    cache.get_signed_url.return_value = None
    service = FileService(FileRepository(db), storage, cache, Mock(), feedback_storage=lambda: feedback)
    permissions = _StubPermissionChecker()
    permissions.granted.update({"content:file:read", "content:file:create", "content:file:delete"})
    container.db_session.override(providers.Callable(_RecordingDb()))
    container.locale_service.override(providers.Object(_StubLocaleService()))
    container.jwt_provider.override(providers.Object(_StubJwtProvider()))
    container.user_read_service.override(providers.Object(_StubUserReadService()))
    container.permission_checker.override(providers.Object(permissions))
    container.file_service.override(providers.Object(service))
    async with AsyncClient(
        transport=ASGITransport(app=get_public_application(container)), base_url="http://testserver/admin/api/v1/content/file/", headers=ADMIN
    ) as client:
        yield client, service, storage
