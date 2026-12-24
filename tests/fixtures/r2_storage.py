"""Private R2 configuration and controlled SDK transport."""

import pytest
from botocore.awsrequest import AWSResponse
from botocore.httpsession import URLLib3Session
from pydantic import SecretStr

from portal.config import settings
from portal.containers.content import ContentContainer

ENDPOINT = "https://example.r2.cloudflarestorage.com"


@pytest.fixture
def r2(monkeypatch):
    for name, value in {
        "STORAGE_BACKEND": "r2",
        "R2_ENDPOINT_URL": ENDPOINT,
        "R2_BUCKET": "rooted-stg",
        "R2_ACCESS_KEY_ID": SecretStr("test-access"),
        "R2_SECRET_ACCESS_KEY": SecretStr("test-secret"),
        "R2_FILES_PREFIX": "media/",
        "R2_FEEDBACK_PREFIX": "reports/",
    }.items():
        monkeypatch.setattr(settings, name, value)
    return ContentContainer()


@pytest.fixture
def requests(monkeypatch):
    sent = []

    def send(self, request):
        sent.append(request)
        response = AWSResponse(request.url, 200, {}, None)
        response._content = b""
        return response

    monkeypatch.setattr(URLLib3Session, "send", send)
    return sent
