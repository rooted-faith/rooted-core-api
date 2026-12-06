"""
Unit tests for Firebase Remote Config Server template client and policy synchronizer (ROO-227).

Verifies REST endpoint path (Server namespace only), ETag / If-Match optimistic concurrency,
HTTP 409/412 conflict mapping, Management REST API `expression` conditions, parameterGroups
collision checks, and malformed defaultValue rejection without any live Firebase calls.
"""

import json
from typing import Any, Optional

import firebase_admin
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from portal.domain.app.ports import OtpTestPolicyConflictError, OtpTestPolicySyncError
from portal.infrastructure.firebase.firebase_otp_test_policy_sync import FirebaseOtpTestPolicySynchronizer, FirebaseRemoteConfigServerTemplateClient

_PRIVATE_KEY = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    .decode()
)

FIXED_EMAILS = [f"test{i:03d}@test.local" for i in range(1, 11)]


def _credentials(project_id: str = "rooted-app-dev") -> dict[str, Any]:
    return {
        "type": "service_account",
        "project_id": project_id,
        "private_key": _PRIVATE_KEY,
        "client_email": f"backend@{project_id}.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }


def _delete_all_apps() -> None:
    for app in list(firebase_admin._apps.values()):
        firebase_admin.delete_app(app)


@pytest.fixture(autouse=True)
def _clean_firebase_apps():
    _delete_all_apps()
    yield
    _delete_all_apps()


class _StubApp:
    def __init__(self, project_id: str) -> None:
        self.project_id = project_id


class _StubJsonHttpClient:
    def __init__(self, *, response_headers: Optional[dict[str, str]] = None, response_body: Any = None, error: Optional[Exception] = None) -> None:
        self.response_headers = response_headers or {"ETag": "etag-99"}
        self.response_body = response_body if response_body is not None else {"parameters": {}, "conditions": []}
        self.error = error
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def headers_and_body(self, method: str, path: str, **kwargs: Any):
        self.calls.append((method, path, kwargs))
        if self.error is not None:
            raise self.error
        return self.response_headers, self.response_body


class _InMemoryTemplateClient:
    def __init__(self, template: dict[str, Any], etag: str = "etag-1") -> None:
        self.template = template
        self.etag = etag
        self.published: list[tuple[dict[str, Any], str]] = []

    async def fetch_server_template(self, app: firebase_admin.App) -> tuple[dict[str, Any], str]:
        return self.template, self.etag

    async def publish_server_template(self, app: firebase_admin.App, template_data: dict[str, Any], etag: str) -> tuple[dict[str, Any], str]:
        self.published.append((template_data, etag))
        return {**template_data, "version": {"versionNumber": "2"}}, "etag-2"


@pytest.mark.asyncio
async def test_rest_client_targets_server_namespace_and_sends_if_match_header(monkeypatch: pytest.MonkeyPatch) -> None:
    http = _StubJsonHttpClient(response_headers={"ETag": "etag-42"}, response_body={"parameters": {}, "conditions": []})
    client = FirebaseRemoteConfigServerTemplateClient()
    monkeypatch.setattr(client, "_build_http_client", lambda _app: http)
    app = _StubApp("rooted-app-dev")

    body, etag = await client.fetch_server_template(app)  # type: ignore[arg-type]
    assert body == {"parameters": {}, "conditions": []}
    assert etag == "etag-42"
    assert http.calls[0] == ("get", "/v1/projects/rooted-app-dev/namespaces/firebase-server/remoteConfig", {})

    _, new_etag = await client.publish_server_template(app, {"parameters": {}}, "etag-42")  # type: ignore[arg-type]
    assert new_etag == "etag-42"
    method, path, kwargs = http.calls[1]
    assert method == "put"
    assert path == "/v1/projects/rooted-app-dev/namespaces/firebase-server/remoteConfig"
    assert kwargs["headers"] == {"If-Match": "etag-42"}


@pytest.mark.asyncio
async def test_rest_client_rejects_wrong_project_and_wildcard_etag() -> None:
    client = FirebaseRemoteConfigServerTemplateClient()

    with pytest.raises(OtpTestPolicySyncError, match="rooted-app-dev"):
        await client.fetch_server_template(_StubApp("rooted-app-prod"))  # type: ignore[arg-type]

    with pytest.raises(OtpTestPolicySyncError, match="non-wildcard ETag"):
        await client.publish_server_template(_StubApp("rooted-app-dev"), {"parameters": {}}, "*")  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [409, 412])
async def test_rest_client_maps_409_and_412_to_conflict_error(monkeypatch: pytest.MonkeyPatch, status_code: int) -> None:
    response = requests.Response()
    response.status_code = status_code
    http = _StubJsonHttpClient(error=requests.exceptions.HTTPError(response=response))
    client = FirebaseRemoteConfigServerTemplateClient()
    monkeypatch.setattr(client, "_build_http_client", lambda _app: http)

    with pytest.raises(OtpTestPolicyConflictError, match=f"HTTP {status_code}"):
        await client.publish_server_template(_StubApp("rooted-app-dev"), {"parameters": {}}, "etag-1")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_rest_client_maps_other_http_errors_to_sync_error(monkeypatch: pytest.MonkeyPatch) -> None:
    response = requests.Response()
    response.status_code = 403
    http = _StubJsonHttpClient(error=requests.exceptions.HTTPError(response=response))
    client = FirebaseRemoteConfigServerTemplateClient()
    monkeypatch.setattr(client, "_build_http_client", lambda _app: http)

    with pytest.raises(OtpTestPolicySyncError, match="HTTP 403"):
        await client.fetch_server_template(_StubApp("rooted-app-dev"))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_synchronizer_preserves_unrelated_management_api_expression_conditions() -> None:
    template = {
        "parameters": {
            "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "valueType": "BOOLEAN"},
            "otp_test_allowlist": {"defaultValue": {"value": "[]"}, "valueType": "JSON"},
            "unrelated_feature": {"defaultValue": {"value": "off"}, "conditionalValues": {"beta_rollout": {"value": "on"}}, "valueType": "STRING"},
        },
        "conditions": [{"name": "beta_rollout", "expression": "percent <= 50", "tagColor": "BLUE"}],
    }
    store = _InMemoryTemplateClient(template)
    sync = FirebaseOtpTestPolicySynchronizer(_credentials(), template_client=store)

    await sync.preflight(FIXED_EMAILS)
    outcome = await sync.synchronize(FIXED_EMAILS)

    assert outcome.project_id == "rooted-app-dev"
    assert outcome.allowlist_count == 10
    assert len(store.published) == 1
    published_template, _ = store.published[0]
    assert published_template["conditions"] == [{"name": "beta_rollout", "expression": "percent <= 50", "tagColor": "BLUE"}]
    assert json.loads(published_template["parameters"]["otp_test_allowlist"]["defaultValue"]["value"]) == FIXED_EMAILS


@pytest.mark.asyncio
async def test_synchronizer_rejects_blocking_management_api_expression_override() -> None:
    template = {
        "parameters": {
            "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "conditionalValues": {"kill_switch": {"value": "false"}}, "valueType": "BOOLEAN"},
            "otp_test_allowlist": {"defaultValue": {"value": "[]"}, "valueType": "JSON"},
        },
        "conditions": [{"name": "kill_switch", "expression": "true"}],
    }
    sync = FirebaseOtpTestPolicySynchronizer(_credentials(), template_client=_InMemoryTemplateClient(template))

    with pytest.raises(OtpTestPolicySyncError, match="conditional override"):
        await sync.preflight(FIXED_EMAILS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "template",
    [
        {
            "parameters": {},
            "parameterGroups": {"otp_group": {"parameters": {"otp_test_allowlist": {"defaultValue": {"value": "[]"}, "valueType": "JSON"}}}},
            "conditions": [],
        },
        {"parameters": {"otp_test_mode_enabled": {"defaultValue": {}}}, "conditions": []},
    ],
    ids=["parameter-group-conflict", "empty-default-value"],
)
async def test_synchronizer_rejects_parameter_group_conflicts_and_empty_default_value(template: dict[str, Any]) -> None:
    sync = FirebaseOtpTestPolicySynchronizer(_credentials(), template_client=_InMemoryTemplateClient(template))

    with pytest.raises(OtpTestPolicySyncError):
        await sync.preflight(FIXED_EMAILS)
