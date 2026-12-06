"""
Preflight and synchronize the Firebase Remote Config Server template for fixed test passcodes (ROO-227).

Targets ONLY the Server template namespace (`firebase-server`) of `rooted-app-dev`, preserves all valid
existing allowlist entries, unrelated parameters, parameter groups, and conditional configuration,
verifies effective evaluation, and publishes with ETag (`If-Match`) optimistic concurrency protection.
"""

import asyncio
import copy
import json
import re
from typing import Any, Optional, Protocol, Sequence

import firebase_admin
import requests
from firebase_admin import _http_client, credentials

from portal.domain.app.entities import OtpTestPolicySyncOutcome
from portal.domain.app.ports import OtpTestPolicyConflictError, OtpTestPolicySyncError
from portal.domain.auth.constants import OTP_TEST_FIREBASE_PROJECT_ID
from portal.domain.auth.otp_test_policy import OtpTestPolicy
from portal.infrastructure.firebase.firebase_otp_test_policy import _DEFAULTS, ALLOWLIST_PARAMETER, FLAG_PARAMETER, _remote_config

_REMOTE_CONFIG_BASE_URL = "https://firebaseremoteconfig.googleapis.com"
_FIREBASE_SYNC_APP_NAME = "rooted-otp-test-policy-sync"
_ALWAYS_TRUE_EXPRESSION = re.compile(r"^(?:true|percent\s*<=\s*100(?:\.0+)?)$", re.IGNORECASE)
_ALWAYS_FALSE_EXPRESSION = re.compile(r"^(?:false|percent\s*<\s*0(?:\.0+)?)$", re.IGNORECASE)


def _require_specific_etag(etag: str) -> str:
    """Validate that an ETag is non-empty and never the wildcard '*'."""
    normalized = etag.strip() if isinstance(etag, str) else ""
    if not normalized or normalized == "*":
        raise OtpTestPolicySyncError("Remote Config Server template requires a specific non-wildcard ETag for concurrency protection")
    return normalized


class ServerTemplateClientPort(Protocol):
    """HTTP transport boundary for reading and publishing a Firebase Remote Config Server template."""

    async def fetch_server_template(self, app: firebase_admin.App) -> tuple[dict[str, Any], str]:
        """Fetch the current Server template JSON and its ETag header."""
        ...

    async def publish_server_template(self, app: firebase_admin.App, template_data: dict[str, Any], etag: str) -> tuple[dict[str, Any], str]:
        """Publish the updated Server template JSON with If-Match concurrency protection; return (template, new_etag)."""
        ...


class FirebaseRemoteConfigServerTemplateClient:
    """REST client for Firebase Remote Config Server templates (`namespaces/firebase-server/remoteConfig`)."""

    def __init__(self, *, timeout_seconds: float = 10.0) -> None:
        self._timeout_seconds = timeout_seconds

    def _build_http_client(self, app: firebase_admin.App) -> _http_client.JsonHttpClient:
        headers = {"X-FIREBASE-CLIENT": f"fire-admin-python/{firebase_admin.__version__}"}
        return _http_client.JsonHttpClient(
            credential=app.credential.get_credential(), base_url=_REMOTE_CONFIG_BASE_URL, headers=headers, timeout=self._timeout_seconds
        )

    @staticmethod
    def _server_template_path(app: firebase_admin.App) -> str:
        if app.project_id != OTP_TEST_FIREBASE_PROJECT_ID:
            raise OtpTestPolicySyncError(f"Refusing to access Remote Config for project {app.project_id!r}; expected {OTP_TEST_FIREBASE_PROJECT_ID!r}")
        return f"/v1/projects/{app.project_id}/namespaces/firebase-server/remoteConfig"

    @staticmethod
    def _extract_etag(headers: Any) -> str:
        if not headers:
            return ""
        for key, value in headers.items():
            if str(key).lower() == "etag" and isinstance(value, str):
                return value.strip()
        return ""

    async def fetch_server_template(self, app: firebase_admin.App) -> tuple[dict[str, Any], str]:
        path = self._server_template_path(app)
        client = self._build_http_client(app)
        loop = asyncio.get_running_loop()
        try:
            headers, body = await loop.run_in_executor(None, lambda: client.headers_and_body("get", path))
        except requests.exceptions.HTTPError as error:
            status = error.response.status_code if error.response is not None else "unknown"
            raise OtpTestPolicySyncError(f"Failed to fetch Firebase Remote Config Server template (HTTP {status})") from error
        except requests.exceptions.RequestException as error:
            raise OtpTestPolicySyncError(f"Failed to fetch Firebase Remote Config Server template ({type(error).__name__})") from error
        if not isinstance(body, dict):
            raise OtpTestPolicySyncError("Firebase Remote Config Server template response must be a JSON object")
        return body, self._extract_etag(headers)

    async def publish_server_template(self, app: firebase_admin.App, template_data: dict[str, Any], etag: str) -> tuple[dict[str, Any], str]:
        path = self._server_template_path(app)
        normalized_etag = _require_specific_etag(etag)
        client = self._build_http_client(app)
        loop = asyncio.get_running_loop()
        try:
            headers, body = await loop.run_in_executor(
                None, lambda: client.headers_and_body("put", path, json=template_data, headers={"If-Match": normalized_etag})
            )
        except requests.exceptions.HTTPError as error:
            status = error.response.status_code if error.response is not None else None
            if status in (409, 412):
                raise OtpTestPolicyConflictError(
                    f"Concurrent edit conflict while publishing Firebase Remote Config Server template (HTTP {status}); refused to force overwrite"
                ) from error
            raise OtpTestPolicySyncError(f"Failed to publish Firebase Remote Config Server template (HTTP {status or 'unknown'})") from error
        except requests.exceptions.RequestException as error:
            raise OtpTestPolicySyncError(f"Failed to publish Firebase Remote Config Server template ({type(error).__name__})") from error
        if not isinstance(body, dict):
            raise OtpTestPolicySyncError("Firebase Remote Config publish response must be a JSON object")
        return body, self._extract_etag(headers) or normalized_etag


class FirebaseOtpTestPolicySynchronizer:
    """Preflight and publish the OTP test-passcode policy on the `rooted-app-dev` Server template."""

    def __init__(self, credentials_dict: Optional[dict], *, template_client: Optional[ServerTemplateClientPort] = None, timeout_seconds: float = 10.0) -> None:
        self._credentials_dict = credentials_dict
        self._template_client = template_client or FirebaseRemoteConfigServerTemplateClient(timeout_seconds=timeout_seconds)
        self._timeout_seconds = timeout_seconds

    def _firebase_app(self) -> firebase_admin.App:
        if not self._credentials_dict:
            raise OtpTestPolicySyncError(f"Firebase credentials are not configured (expected project {OTP_TEST_FIREBASE_PROJECT_ID!r})")
        try:
            credential = credentials.Certificate(self._credentials_dict)
        except Exception as error:  # noqa: BLE001 - malformed credentials must fail cleanly without leaking secrets
            raise OtpTestPolicySyncError(f"Firebase credentials are invalid ({type(error).__name__})") from error

        if credential.project_id != OTP_TEST_FIREBASE_PROJECT_ID:
            raise OtpTestPolicySyncError(f"Firebase project {credential.project_id!r} does not match required {OTP_TEST_FIREBASE_PROJECT_ID!r}")

        try:
            app = firebase_admin.get_app(_FIREBASE_SYNC_APP_NAME)
        except ValueError:
            options = {"projectId": credential.project_id, "httpTimeout": self._timeout_seconds}
            app = firebase_admin.initialize_app(credential, options, name=_FIREBASE_SYNC_APP_NAME)

        if app.project_id != OTP_TEST_FIREBASE_PROJECT_ID:
            raise OtpTestPolicySyncError(f"Firebase app project {app.project_id!r} does not match required {OTP_TEST_FIREBASE_PROJECT_ID!r}")
        return app

    @staticmethod
    def _parse_allowlist_rules(raw_value: str, *, context_label: str) -> list[str]:
        try:
            parsed = json.loads(raw_value)
        except (ValueError, RecursionError) as error:
            raise OtpTestPolicySyncError(f"{context_label}: {ALLOWLIST_PARAMETER} is not valid JSON") from error
        if not isinstance(parsed, list) or not all(isinstance(rule, str) for rule in parsed):
            raise OtpTestPolicySyncError(f"{context_label}: {ALLOWLIST_PARAMETER} must be a JSON array of strings")
        policy = OtpTestPolicy(project_id=OTP_TEST_FIREBASE_PROJECT_ID, test_mode_enabled=True, allowlist=tuple(parsed))
        if not policy.allowlist_is_valid:
            raise OtpTestPolicySyncError(f"{context_label}: {ALLOWLIST_PARAMETER} contains an unsupported or invalid rule")
        return parsed

    @staticmethod
    def _validate_existing_parameter(param_name: str, param: Any) -> Optional[str]:
        """Validate a Remote Config parameter dict and return its defaultValue.value if present."""
        if not isinstance(param, dict):
            raise OtpTestPolicySyncError(f"Existing {param_name} parameter must be a JSON object")
        if "conditionalValues" in param and not isinstance(param["conditionalValues"], dict):
            raise OtpTestPolicySyncError(f"Existing {param_name}.conditionalValues must be a JSON object")
        default_value = param.get("defaultValue")
        if default_value is None:
            return None
        if not isinstance(default_value, dict):
            raise OtpTestPolicySyncError(f"Existing {param_name}.defaultValue must be a JSON object")
        if default_value.get("useInAppDefault"):
            raise OtpTestPolicySyncError(f"Existing {param_name} uses useInAppDefault instead of an explicit value")
        if "value" not in default_value:
            raise OtpTestPolicySyncError(f"Existing {param_name}.defaultValue is missing 'value'")
        value = default_value["value"]
        if not isinstance(value, str):
            raise OtpTestPolicySyncError(f"Existing {param_name}.defaultValue.value must be a string")
        return value

    @staticmethod
    def _check_parameter_groups_for_conflicts(template_data: dict[str, Any]) -> None:
        raw_groups = template_data.get("parameterGroups")
        if "parameterGroups" in template_data and not isinstance(raw_groups, dict):
            raise OtpTestPolicySyncError("Remote Config Server template 'parameterGroups' must be a JSON object")
        if not isinstance(raw_groups, dict):
            return
        for group_name, group in raw_groups.items():
            if not isinstance(group, dict):
                continue
            group_params = group.get("parameters")
            if not isinstance(group_params, dict):
                continue
            for key in (FLAG_PARAMETER, ALLOWLIST_PARAMETER):
                if key in group_params:
                    raise OtpTestPolicySyncError(
                        f"Parameter {key!r} is defined inside parameterGroup {group_name!r}; "
                        "move it to top-level Server template parameters before synchronizing"
                    )

    @staticmethod
    def _merge_allowlist(existing_rules: Sequence[str], required_emails: Sequence[str]) -> tuple[list[str], list[str]]:
        merged_rules: list[str] = []
        seen: set[str] = set()
        for rule in existing_rules:
            normalized = rule.strip().lower()
            if normalized not in seen:
                seen.add(normalized)
                merged_rules.append(rule)

        added_emails: list[str] = []
        for email in required_emails:
            normalized = email.strip().lower()
            if normalized not in seen:
                seen.add(normalized)
                merged_rules.append(normalized)
                added_emails.append(normalized)
        return merged_rules, added_emails

    @classmethod
    def _to_sdk_evaluable_condition(cls, raw_condition: Any, *, referenced_by_policy: bool) -> Optional[dict[str, Any]]:
        """
        Convert a Remote Config condition entry into the compiled schema expected by
        `firebase_admin.remote_config.ServerTemplate.evaluate()`.

        The Management REST API returns `{"name": "...", "expression": "..."}`, whereas the
        SDK's `_ConditionEvaluator` expects `{"name": "...", "condition": {...}}`.
        Unrelated expression-only conditions are omitted from the evaluation copy (while remaining
        preserved verbatim in the published template). Policy-referenced expression conditions are
        translated when unambiguous, or rejected if an unconditional expression could block eligibility.
        """
        if not isinstance(raw_condition, dict):
            raise OtpTestPolicySyncError("Remote Config Server template contains a malformed condition entry")
        name = raw_condition.get("name")
        if not isinstance(name, str) or not name:
            raise OtpTestPolicySyncError("Remote Config Server template condition is missing a valid 'name'")

        if isinstance(raw_condition.get("condition"), dict):
            return raw_condition

        expression = raw_condition.get("expression")
        if not isinstance(expression, str):
            raise OtpTestPolicySyncError(f"Remote Config Server template condition {name!r} has neither 'condition' nor 'expression'")

        if not referenced_by_policy:
            return None

        expr = expression.strip()
        if _ALWAYS_TRUE_EXPRESSION.fullmatch(expr):
            return {"name": name, "condition": {"true": {}}}
        if _ALWAYS_FALSE_EXPRESSION.fullmatch(expr):
            return {"name": name, "condition": {"false": {}}}
        # Positive custom-signal expressions never match FirebaseOtpTestPolicy's empty evaluation context.
        if "custom." in expr or "signal" in expr.lower():
            return {"name": name, "condition": {"false": {}}}
        # Treat any other non-trivial expression on policy parameters conservatively as potentially active.
        return {"name": name, "condition": {"true": {}}}

    @classmethod
    def _verify_effective_evaluation(cls, app: firebase_admin.App, merged_template: dict[str, Any], normalized_required: Sequence[str]) -> None:
        parameters = merged_template.get("parameters") or {}
        policy_condition_names: set[str] = set()
        for key in (FLAG_PARAMETER, ALLOWLIST_PARAMETER):
            param = parameters.get(key)
            if isinstance(param, dict) and isinstance(param.get("conditionalValues"), dict):
                policy_condition_names.update(param["conditionalValues"].keys())

        evaluable_conditions: list[dict[str, Any]] = []
        for raw_condition in merged_template.get("conditions") or []:
            cond_name = raw_condition.get("name") if isinstance(raw_condition, dict) else None
            converted = cls._to_sdk_evaluable_condition(raw_condition, referenced_by_policy=cond_name in policy_condition_names)
            if converted is not None:
                evaluable_conditions.append(converted)

        evaluable_template = {
            "parameters": {key: parameters[key] for key in (FLAG_PARAMETER, ALLOWLIST_PARAMETER) if key in parameters},
            "conditions": evaluable_conditions,
        }

        try:
            evaluated = _remote_config().init_server_template(app=app, default_config=_DEFAULTS, template_data_json=json.dumps(evaluable_template)).evaluate()
        except Exception as error:  # noqa: BLE001 - malformed conditions/template must fail cleanly
            raise OtpTestPolicySyncError(f"Merged Remote Config Server template failed SDK evaluation ({type(error).__name__})") from error

        effective_flag = evaluated.get_string(FLAG_PARAMETER)
        if effective_flag != "true":
            raise OtpTestPolicySyncError(
                f"Effective Remote Config evaluation does not enable {FLAG_PARAMETER} (got {effective_flag!r}); "
                "a conditional override is blocking test-passcode eligibility"
            )

        effective_allowlist_raw = evaluated.get_string(ALLOWLIST_PARAMETER)
        effective_rules = cls._parse_allowlist_rules(effective_allowlist_raw, context_label="Effective evaluated policy is invalid")
        effective_policy = OtpTestPolicy(project_id=app.project_id, test_mode_enabled=True, allowlist=tuple(effective_rules))
        ineligible = [email for email in normalized_required if not effective_policy.permits(email)]
        if ineligible:
            raise OtpTestPolicySyncError(
                f"Effective Remote Config evaluation leaves {len(ineligible)} fixed test identity/identities ineligible; "
                "a conditional override on otp_test_allowlist is blocking eligibility"
            )

    @classmethod
    def _validate_and_merge_template(
        cls, app: firebase_admin.App, template_data: dict[str, Any], etag: str, required_emails: Sequence[str]
    ) -> tuple[dict[str, Any], list[str], int]:
        _require_specific_etag(etag)
        if not isinstance(template_data, dict):
            raise OtpTestPolicySyncError("Remote Config Server template must be a JSON object")

        raw_parameters = template_data.get("parameters")
        if "parameters" in template_data and not isinstance(raw_parameters, dict):
            raise OtpTestPolicySyncError("Remote Config Server template 'parameters' must be a JSON object")
        raw_conditions = template_data.get("conditions")
        if "conditions" in template_data and not isinstance(raw_conditions, list):
            raise OtpTestPolicySyncError("Remote Config Server template 'conditions' must be a JSON array")
        cls._check_parameter_groups_for_conflicts(template_data)

        parameters = raw_parameters or {}

        existing_flag_param = parameters.get(FLAG_PARAMETER)
        if existing_flag_param is not None:
            flag_value = cls._validate_existing_parameter(FLAG_PARAMETER, existing_flag_param)
            if flag_value is not None and flag_value not in ("true", "false"):
                raise OtpTestPolicySyncError(f"Existing {FLAG_PARAMETER} is not a boolean ('true' or 'false')")

        existing_rules: list[str] = []
        existing_allowlist_param = parameters.get(ALLOWLIST_PARAMETER)
        if existing_allowlist_param is not None:
            raw_allowlist = cls._validate_existing_parameter(ALLOWLIST_PARAMETER, existing_allowlist_param)
            if raw_allowlist is not None:
                existing_rules = cls._parse_allowlist_rules(raw_allowlist, context_label="Existing policy is invalid")

        normalized_required = [email.strip().lower() for email in required_emails]
        merged_rules, added_emails = cls._merge_allowlist(existing_rules, normalized_required)

        merged_policy = OtpTestPolicy(project_id=app.project_id, test_mode_enabled=True, allowlist=tuple(merged_rules))
        if not merged_policy.allowlist_is_valid:
            raise OtpTestPolicySyncError(f"Resulting {ALLOWLIST_PARAMETER} contains an unsupported or invalid rule")

        # Preserve unrelated template settings, parameter groups, conditions, and conditionalValues verbatim.
        merged_template = copy.deepcopy(template_data)
        merged_template.pop("etag", None)
        merged_parameters = merged_template.setdefault("parameters", {})

        flag_param = copy.deepcopy(existing_flag_param) if isinstance(existing_flag_param, dict) else {}
        flag_param["defaultValue"] = {"value": "true"}
        flag_param["valueType"] = "BOOLEAN"
        merged_parameters[FLAG_PARAMETER] = flag_param

        allowlist_param = copy.deepcopy(existing_allowlist_param) if isinstance(existing_allowlist_param, dict) else {}
        allowlist_param["defaultValue"] = {"value": json.dumps(merged_rules)}
        allowlist_param["valueType"] = "JSON"
        merged_parameters[ALLOWLIST_PARAMETER] = allowlist_param

        cls._verify_effective_evaluation(app, merged_template, normalized_required)
        return merged_template, added_emails, len(merged_rules)

    async def preflight(self, required_emails: Sequence[str]) -> None:
        app = self._firebase_app()
        template_data, etag = await self._template_client.fetch_server_template(app)
        self._validate_and_merge_template(app, template_data, etag, required_emails)

    async def synchronize(self, required_emails: Sequence[str]) -> OtpTestPolicySyncOutcome:
        app = self._firebase_app()
        template_data, etag = await self._template_client.fetch_server_template(app)
        merged_template, added_emails, allowlist_count = self._validate_and_merge_template(app, template_data, etag, required_emails)
        published_template, published_etag = await self._template_client.publish_server_template(app, merged_template, etag)

        version_obj = published_template.get("version")
        version_number = str(version_obj["versionNumber"]) if isinstance(version_obj, dict) and version_obj.get("versionNumber") is not None else None
        return OtpTestPolicySyncOutcome(
            project_id=app.project_id,
            etag=published_etag,
            version_number=version_number,
            allowlist_count=allowlist_count,
            added_emails=added_emails,
            test_mode_enabled=True,
        )
