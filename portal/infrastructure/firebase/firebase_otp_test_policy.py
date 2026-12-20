"""
Read the test passcode policy from Firebase Remote Config's server template (ADR 0016).
"""

import asyncio
import importlib
import json
import logging
import re
import time
from typing import Any, Callable, Optional

import firebase_admin
from firebase_admin import credentials

from portal.config import settings
from portal.domain.auth.constants import OTP_TEST_FIREBASE_PROJECT_ID, OTP_TEST_POLICY_REFRESH_SECONDS, REVIEW_FIREBASE_PROJECT_ID, REVIEW_STORES
from portal.domain.auth.otp_test_policy import OtpTestPolicy
from portal.libs.logger import logger

FLAG_PARAMETER = "otp_test_mode_enabled"
ALLOWLIST_PARAMETER = "otp_test_allowlist"
_DEFAULTS = {FLAG_PARAMETER: "false", ALLOWLIST_PARAMETER: "[]"}

_RETRY_AFTER_FAILURE_SECONDS = 10.0
_FIREBASE_APP_NAME = "rooted-otp-test-policy"


def _remote_config() -> Any:
    """Import the SDK module without letting its module-level logging.basicConfig reconfigure the root logger."""
    root_logger = logging.getLogger()
    guard = logging.NullHandler()
    root_logger.addHandler(guard)
    try:
        return importlib.import_module("firebase_admin.remote_config")
    finally:
        root_logger.removeHandler(guard)


class FirebaseOtpTestPolicy:
    """
    Implements OtpTestPolicyPort with a snapshot that is refreshed once it is 60 seconds old.

    Uses its own named Firebase App pinned to the allowed project, so it neither depends on nor
    affects the default App that push delivery uses. Every problem resolves to "no policy".
    """

    def __init__(self, credentials_dict: Optional[dict], clock: Callable[[], float] = time.monotonic, load_timeout_seconds: float = 5.0):
        self._credentials_dict = credentials_dict
        self._clock = clock
        self._load_timeout_seconds = load_timeout_seconds
        self._lock = asyncio.Lock()
        self._policy: Optional[OtpTestPolicy] = None
        self._expires_at: Optional[float] = None
        self._retry_at: Optional[float] = None

    async def current(self) -> Optional[OtpTestPolicy]:
        async with self._lock:
            now = self._clock()
            if self._expires_at is not None and now < self._expires_at:
                return self._policy
            self._policy = None
            self._expires_at = None
            if self._retry_at is not None and now < self._retry_at:
                return None
            try:
                policy = await asyncio.wait_for(self._load(), timeout=self._load_timeout_seconds)
            except Exception as error:  # noqa: BLE001 - any SDK, credential, or template failure means email mode
                logger.warning(f"Test passcode policy could not be loaded: {type(error).__name__}")
                self._retry_at = self._clock() + _RETRY_AFTER_FAILURE_SECONDS
                return None
            self._policy = policy
            self._expires_at = now + OTP_TEST_POLICY_REFRESH_SECONDS
            self._retry_at = None
            return policy

    async def _load(self) -> Optional[OtpTestPolicy]:
        app = _firebase_app(self._credentials_dict, OTP_TEST_FIREBASE_PROJECT_ID, _FIREBASE_APP_NAME, self._load_timeout_seconds)
        if app is None:
            return None
        template = await _remote_config().get_server_template(app=app, default_config=_DEFAULTS)
        config = template.evaluate()
        return self._validate(app.project_id, config.get_string(FLAG_PARAMETER), config.get_string(ALLOWLIST_PARAMETER))

    @staticmethod
    def _validate(project_id: str, flag: str, allowlist: str) -> Optional[OtpTestPolicy]:
        if flag not in ("true", "false"):
            logger.warning(f"{FLAG_PARAMETER} is not a boolean; test passcodes are unavailable")
            return None
        try:
            rules = json.loads(allowlist)
        except ValueError, RecursionError:
            rules = None
        if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
            logger.warning(f"{ALLOWLIST_PARAMETER} is not a JSON array of strings; test passcodes are unavailable")
            return None
        policy = OtpTestPolicy(project_id=project_id, test_mode_enabled=flag == "true", allowlist=tuple(rules))
        if not policy.allowlist_is_valid:
            logger.warning(f"{ALLOWLIST_PARAMETER} contains an unsupported rule; test passcodes are unavailable")
            return None
        return policy


def _firebase_app(credentials_dict: Optional[dict], project_id: str, name: str, timeout: float) -> Optional[firebase_admin.App]:
    if not credentials_dict:
        logger.warning("Firebase credentials are not configured; test passcodes are unavailable")
        return None
    credential = credentials.Certificate(credentials_dict)
    if credential.project_id != project_id:
        logger.warning("Firebase credentials belong to a project without test passcodes")
        return None
    try:
        app = firebase_admin.get_app(name)
    except ValueError:
        options = {"projectId": credential.project_id, "httpTimeout": timeout}
        app = firebase_admin.initialize_app(credential, options, name=name)
    return app if app.project_id == project_id else None


class FirebaseReviewPolicy:
    """Read through on every review request and redemption. Never reuse a stale grant."""

    def __init__(self, credentials_dict: Optional[dict]):
        self._credentials_dict = credentials_dict

    async def generation(self, email: str) -> Optional[str]:
        store = REVIEW_STORES.get(email)
        if settings.explicit_env != "prod" or not store:
            return None
        key = f"otp_review_{store}_generation"
        try:
            app = _firebase_app(self._credentials_dict, REVIEW_FIREBASE_PROJECT_ID, "rooted-review-policy", 5.0)
            if app is None:
                return None
            template = await asyncio.wait_for(_remote_config().get_server_template(app=app, default_config={key: "0"}), timeout=5)
            value = template.evaluate().get_string(key)
            return value if re.fullmatch(r"[1-9][0-9]{0,8}", value) else None
        except Exception as error:  # noqa: BLE001 - fail closed on SDK, credentials and template errors
            logger.warning(f"Review policy unavailable: {type(error).__name__}")
            return None
