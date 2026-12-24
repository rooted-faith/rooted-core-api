"""Exercise FileStoragePort with real SDK signing and no external requests."""

from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from botocore.awsrequest import AWSResponse
from botocore.httpsession import URLLib3Session
from pydantic import SecretStr

from portal.application.content.commands import UploadFileCommand
from portal.application.content.file_service import FileService
from portal.application.content.results import FileBaseResult
from portal.config import settings
from portal.domain.content.constants import FilePurpose
from portal.domain.content.ports import FileStorageError
from portal.exceptions.responses import ApiBaseException
from tests.fixtures.r2_storage import ENDPOINT
from tests.fixtures.r2_storage import r2 as r2
from tests.fixtures.r2_storage import requests as requests


@pytest.mark.asyncio
async def test_private_upload(r2, requests):
    storage = r2.file_storage()
    assert (storage.storage_name, storage.bucket, storage.region, storage.blob_prefix) == ("r2", "rooted-stg", "auto", "media")
    await storage.put_object(key="media/a.png", body=b"image", content_type="image/png", metadata={"file_id": "123"})
    (request,) = requests
    assert request.method == "PUT"
    assert request.url == ENDPOINT + "/rooted-stg/media/a.png"
    assert request.body.read() == b"image"
    assert request.headers["Content-Type"] == b"image/png"
    assert request.headers["x-amz-meta-file_id"] == b"123"
    assert request.headers["Cache-Control"] == b"private, no-store"
    assert "x-amz-acl" not in request.headers


@pytest.mark.asyncio
async def test_feedback_upload_uses_the_configured_private_prefix(r2, requests, mocker):
    r2.file_repository.override(mocker.AsyncMock())
    r2.file_cache.override(mocker.AsyncMock())
    r2.rbac_audit_service.override(mocker.Mock())
    result = await r2.file_service().upload_file(UploadFileCommand(filename="a.png", content=b"image", purpose=FilePurpose.FEEDBACK))
    (request,) = requests
    assert request.url == f"{ENDPOINT}/rooted-stg/reports/{result.id}.png"
    assert request.headers["Cache-Control"] == b"private, no-store"


@pytest.mark.asyncio
async def test_private_feedback_read_is_short_lived_and_scoped(r2, requests):
    storage = r2.feedback_storage()
    url = await storage.generate_signed_read_url(key="reports/a b.png", expiry_seconds=90)
    parts = urlsplit(url)
    assert parts.scheme == "https"
    assert parts.hostname == "example.r2.cloudflarestorage.com"
    assert parts.path == "/rooted-stg/reports/a%20b.png"
    query = parse_qs(parts.query)
    assert query["X-Amz-Expires"] == ["90"]
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Signature"]
    assert "test-secret" not in url
    default_url = await storage.generate_signed_read_url(key="reports/a.png")
    assert parse_qs(urlsplit(default_url).query)["X-Amz-Expires"] == ["300"]
    assert not requests


@pytest.mark.asyncio
async def test_delete_returns_only_successful_keys(r2, monkeypatch):
    sent = []

    def send(self, request):
        sent.append((request.method, request.url))
        denied = request.url.endswith("/denied")
        response = AWSResponse(request.url, 403 if denied else 204, {}, None)
        response._content = b"<Error><Code>AccessDenied</Code></Error>" if denied else b""
        return response

    monkeypatch.setattr(URLLib3Session, "send", send)
    storage = r2.file_storage()
    assert await storage.delete_objects([]) == []
    assert await storage.delete_objects(["media/denied", "media/ok"]) == ["media/ok"]
    assert sent == [("DELETE", ENDPOINT + "/rooted-stg/media/denied"), ("DELETE", ENDPOINT + "/rooted-stg/media/ok")]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["reports/a", "media-other/a", "media/../reports/a", "media/", "media//a"])
async def test_rejects_out_of_scope_keys_before_any_request(r2, requests, key):
    storage = r2.file_storage()
    with pytest.raises(FileStorageError):
        await storage.generate_signed_read_url(key=key)
    with pytest.raises(FileStorageError):
        await storage.put_object(key=key, body=b"x", content_type="image/png", metadata={})
    with pytest.raises(FileStorageError):
        await storage.delete_objects(["media/a", key])
    assert not requests


@pytest.mark.parametrize("prefix", ["", "/reports", "media", "media/feedback", "../reports", "reports//nested"])
def test_invalid_or_overlapping_prefixes_fail_closed(r2, monkeypatch, prefix):
    monkeypatch.setattr(settings, "R2_FEEDBACK_PREFIX", prefix)
    with pytest.raises(FileStorageError):
        r2.file_storage()
    with pytest.raises(FileStorageError):
        r2.feedback_storage()


@pytest.mark.asyncio
async def test_file_service_does_not_reuse_or_cache_private_r2_urls(r2, mocker):
    cache = mocker.AsyncMock()
    cache.get_signed_url.return_value = "stale"
    repository = mocker.AsyncMock()
    service = FileService(repository, r2.file_storage(), cache, mocker.Mock())
    file = FileBaseResult(id=uuid4(), original_name="a", key="media/a", storage="r2", bucket="rooted-stg", region="auto")
    repository.get_by_id.return_value = file
    url = await service.get_signed_url(file=file, expiration=3600)
    assert url
    assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == ["300"]
    cache.set_signed_url.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_failure_does_not_disclose_sdk_details(r2, monkeypatch, caplog, mocker):
    def send(self, request):
        response = AWSResponse(request.url, 403, {}, None)
        response._content = b"<Error><Code>AccessDenied</Code><Message>test-secret ?X-Amz-Signature=private</Message></Error>"
        return response

    monkeypatch.setattr(URLLib3Session, "send", send)
    service = FileService(mocker.AsyncMock(), r2.file_storage(), mocker.AsyncMock(), mocker.Mock())
    with pytest.raises(ApiBaseException) as error:
        await service.upload_file(UploadFileCommand(filename="a.txt", content=b"x", check_duplicates=False))
    assert error.value.status_code == 503
    assert error.value.debug_detail is None
    for value in ["test-access", "test-secret", "X-Amz-Signature"]:
        assert value not in caplog.text + str(error.value)


@pytest.mark.asyncio
async def test_read_refuses_other_bucket_or_nonpositive_expiry(r2):
    storage = r2.feedback_storage()
    with pytest.raises(FileStorageError):
        await storage.generate_signed_read_url(key="reports/a", bucket="rooted-prod")
    with pytest.raises(FileStorageError):
        await storage.generate_signed_read_url(key="reports/a", expiry_seconds=0)


@pytest.mark.parametrize(
    "field,value",
    [
        ("R2_ACCESS_KEY_ID", SecretStr("")),
        ("R2_SECRET_ACCESS_KEY", SecretStr(" ")),
        ("R2_BUCKET", ""),
        ("R2_ENDPOINT_URL", "http://example.r2.cloudflarestorage.com"),
        ("R2_ENDPOINT_URL", "https://example.org"),
    ],
)
def test_invalid_config_never_falls_back_to_ambient_credentials_or_aws(r2, monkeypatch, field, value):
    monkeypatch.setattr(settings, field, value)
    with pytest.raises(FileStorageError):
        r2.file_storage()


def test_azure_general_files_can_coexist_with_r2_feedback(r2, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "azure_blob")
    monkeypatch.setattr(settings, "AZURE_STORAGE_CONNECTION_STRING", None)
    assert r2.file_storage().storage_name == "azure_blob"
    assert r2.file_storage().cache_signed_urls
    assert r2.feedback_storage().storage_name == "r2"
