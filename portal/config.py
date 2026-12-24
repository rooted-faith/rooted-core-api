"""
Configuration
"""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

import yaml
from dotenv import load_dotenv
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, EnvSettingsSource, PydanticBaseSettingsSource

from portal.libs.rate_limit.config import RateLimitersConfig
from portal.libs.shared import Converter

load_dotenv()


class CustomSource(EnvSettingsSource):
    def prepare_field_value(self, field_name: str, field: FieldInfo, value: Any, value_is_complex: bool) -> Any:
        """
        Prepare field value for custom source.
        :param field_name:
        :param field:
        :param value:
        :param value_is_complex:
        :return:
        """
        if field.annotation is bool:
            return Converter.to_bool(value, default=field.default or False)
        if isinstance(list[str], type(field.annotation)):
            if value is None:
                default = field.default
                return list(default) if default is not None else []
            if isinstance(value, list):
                return value
            return list(value.split(","))
        return value


class ReviewIdentity(NamedTuple):
    auth_id: str
    fellowship_id: str
    secret: SecretStr


class Configuration(BaseSettings):
    """
    Configuration
    """

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (CustomSource(settings_cls),)

    @field_validator("ENV")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        if value not in {"dev", "test", "stg", "prod"}:
            raise ValueError("ENV must be dev, test, stg or prod")
        return value

    # [App Base]
    APP_NAME: str = "rooted-core-api"
    ENV: str = os.getenv(key="ENV", default="dev").lower()
    APP_VERSION: str = os.getenv(key="VERSION", default="v0.1.0")
    IS_PROD: bool = ENV == "prod"
    IS_DEV: bool = ENV not in ["prod", "stg"]
    APP_FQDN: str = os.getenv(key="APP_FQDN", default="localhost")
    BASE_URL: str = f"https://{APP_FQDN}" if not IS_DEV else f"http://{APP_FQDN}"  # noqa
    ADMIN_PORTAL_URL: str = os.getenv(key="ADMIN_PORTAL_URL", default="http://localhost:5173")
    DEFAULT_LOCALE: str = os.getenv(key="DEFAULT_LOCALE", default="en")

    # [FastAPI]
    HOST: str = os.getenv(key="HOST", default="127.0.0.1")
    PORT: int = os.getenv(key="PORT", default=8000)
    DOCS_BASIC_AUTH_USERNAME: str = os.getenv(key="DOCS_BASIC_AUTH_USERNAME", default="developer")
    DOCS_BASIC_AUTH_PASSWORD: str = os.getenv(key="DOCS_BASIC_AUTH_PASSWORD", default="developer")

    # [CORS]
    CORS_ALLOWED_ORIGINS: list[str] = os.getenv(key="CORS_ALLOWED_ORIGINS", default="*").split()
    CORS_ALLOW_ORIGINS_REGEX: str | None = os.getenv(key="CORS_ALLOW_ORIGINS_REGEX")

    # [STORAGE]
    STORAGE_BACKEND: str = os.getenv(key="STORAGE_BACKEND", default="azure_blob")
    R2_ENDPOINT_URL: str = ""
    R2_ACCESS_KEY_ID: SecretStr = SecretStr("")
    R2_SECRET_ACCESS_KEY: SecretStr = SecretStr("")
    R2_BUCKET: str = ""
    R2_FILES_PREFIX: str = "files"
    R2_FEEDBACK_PREFIX: str = "feedback"
    AZURE_STORAGE_ACCOUNT_NAME: str | None = os.getenv(key="AZURE_STORAGE_ACCOUNT_NAME", default=None)
    AZURE_STORAGE_CONNECTION_STRING: str | None = os.getenv(key="AZURE_STORAGE_CONNECTION_STRING", default=None)
    AZURE_STORAGE_CONTAINER_NAME: str = os.getenv(key="AZURE_STORAGE_CONTAINER_NAME", default="files")
    AZURE_STORAGE_REGION: str = os.getenv(key="AZURE_STORAGE_REGION", default="eastus")
    AZURE_STORAGE_BLOB_PREFIX: str = os.getenv(key="AZURE_STORAGE_BLOB_PREFIX", default=f"original_files/{ENV}")
    AZURE_BLOB_CACHE_CONTROL: str = os.getenv(key="AZURE_BLOB_CACHE_CONTROL", default="max-age=86400")
    SIGNED_URL_EXPIRY_SECONDS: int = int(os.getenv(key="SIGNED_URL_EXPIRY_SECONDS", default="3600"))
    AWS_S3_CACHE_CONTROL: str = os.getenv(key="AWS_S3_CACHE_CONTROL", default="max-age=86400")
    MAX_UPLOAD_SIZE: int = int(os.getenv(key="MAX_UPLOAD_SIZE", default=5 * 1024 * 1024))  # 5MB

    # [Redis]
    REDIS_URL: str | None = os.getenv(key="REDIS_URL")
    REDIS_DB: int = int(os.getenv(key="REDIS_DB", default="0"))
    RATE_LIMITER_REDIS_DB: int = int(os.getenv(key="RATE_LIMITER_REDIS_DB", default="0"))
    # Single trusted client-IP header for rate limiting, audit logs, and refresh tokens (e.g. True-Client-IP).
    # Unset = connection IP only.
    TRUSTED_CLIENT_IP_HEADER: str | None = os.getenv(key="TRUSTED_CLIENT_IP_HEADER") or None

    # [Database]
    DATABASE_HOST: str = os.getenv(key="DATABASE_HOST", default="localhost")
    DATABASE_USER: str = os.getenv(key="DATABASE_USER", default="postgres")
    DATABASE_PASSWORD: str = os.getenv(key="DATABASE_PASSWORD", default="")
    DATABASE_PORT: str = os.getenv(key="DATABASE_PORT", default="5432")
    DATABASE_NAME: str = os.getenv(key="DATABASE_NAME", default="postgres")
    DATABASE_SCHEMA: str = os.getenv(key="DATABASE_SCHEMA", default="public")
    DATABASE_CONNECTION_POOL_MAX_SIZE: int = os.getenv("DATABASE_CONNECTION_POOL_MAX_SIZE", 10)
    DATABASE_APPLICATION_NAME: str = APP_NAME

    DATABASE_POOL: bool = os.getenv("DATABASE_POOL", True)
    SQL_ECHO: bool = os.getenv("SQL_ECHO", False)
    SQLALCHEMY_DATABASE_URI: str = f"postgresql://{DATABASE_USER}:{DATABASE_PASSWORD}@{DATABASE_HOST}:{DATABASE_PORT}/{DATABASE_NAME}"
    ASYNC_DATABASE_URL: str = f"postgresql+asyncpg://{DATABASE_USER}:{DATABASE_PASSWORD}@{DATABASE_HOST}:{DATABASE_PORT}/{DATABASE_NAME}"

    # [JWT]
    JWT_SECRET_KEY: str = os.getenv(key="JWT_SECRET_KEY", default="change-me-in-production")
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv(key="JWT_ACCESS_TOKEN_EXPIRE_MINUTES", default="15"))
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(os.getenv(key="REFRESH_TOKEN_EXPIRE_DAYS", default="7"))
    REFRESH_TOKEN_HASH_SALT: str = os.getenv(key="REFRESH_TOKEN_HASH_SALT", default="")
    REFRESH_TOKEN_HASH_PEPPER: str = os.getenv(key="REFRESH_TOKEN_HASH_PEPPER", default="")

    # [Password Reset]
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = int(os.getenv(key="PASSWORD_RESET_TOKEN_EXPIRE_MINUTES", default="60"))
    PASSWORD_RESET_TOKEN_SALT: str = os.getenv(key="PASSWORD_RESET_TOKEN_SALT", default="")

    # [App email OTP — ADR 0008. Short numeric passcode, hashed in Redis with a short TTL.]
    OTP_CODE_EXPIRE_MINUTES: int = int(os.getenv(key="OTP_CODE_EXPIRE_MINUTES", default="10"))
    OTP_REQUEST_MAX_PER_WINDOW: int = int(os.getenv(key="OTP_REQUEST_MAX_PER_WINDOW", default="3"))
    OTP_REQUEST_WINDOW_SECONDS: int = int(os.getenv(key="OTP_REQUEST_WINDOW_SECONDS", default="600"))
    # [Test passcode override, exactly six ASCII digits — ADR 0016. Missing or malformed uses the backend default; only dev/stg test identities can use it.]
    REVIEW_APPLE_CODE: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    REVIEW_GOOGLE_CODE: SecretStr = Field(default=SecretStr(""), exclude=True, repr=False)
    REVIEW_APPLE_AUTH_ID: str = ""
    REVIEW_GOOGLE_AUTH_ID: str = ""
    REVIEW_APPLE_FELLOWSHIP_ID: str = ""
    REVIEW_GOOGLE_FELLOWSHIP_ID: str = ""
    OTP_FIXED_CODE: str = os.getenv(key="OTP_FIXED_CODE", default="")
    # [OTP email delivery via Resend. An unset key fails email-mode requests in every environment.]
    RESEND_API_KEY: str = os.getenv(key="RESEND_API_KEY", default="")
    OTP_EMAIL_SENDER: str = os.getenv(key="OTP_EMAIL_SENDER", default="Rooted <account@rootedfaith.app>")

    # [Resend email event webhooks. Svix signing secret (whsec_...); empty makes the endpoint fail so Resend retries.]
    RESEND_WEBHOOK_SECRET: str = os.getenv(key="RESEND_WEBHOOK_SECRET", default="")

    # [Admin Google ID-token sign-in — ADR 0006. Comma-separated Client ID allowlist; empty disables Google admin sign-in.]
    GOOGLE_ADMIN_CLIENT_IDS: str = os.getenv(key="GOOGLE_ADMIN_CLIENT_IDS", default="")

    # [End-user Google ID-token sign-in — ADR 0008. Comma-separated Client ID allowlist; empty disables Google app sign-in.]
    GOOGLE_APP_CLIENT_IDS: str = os.getenv(key="GOOGLE_APP_CLIENT_IDS", default="")

    # [End-user Apple identity-token sign-in — ADR 0008. Comma-separated App/Services ID allowlist.]
    APPLE_APP_CLIENT_IDS: str = os.getenv(key="APPLE_APP_CLIENT_IDS", default="")

    # [Member web apps — Origin -> app_code for /api/v1 auth]
    MEMBER_WEB_APPS: str = os.getenv(key="MEMBER_WEB_APPS", default="rooted-app|http://localhost:5174")

    # [Token Blacklist]
    TOKEN_BLACKLIST_REDIS_DB: int = int(os.getenv(key="TOKEN_BLACKLIST_REDIS_DB", default="1"))
    TOKEN_BLACKLIST_CLEANUP_INTERVAL: int = int(os.getenv(key="TOKEN_BLACKLIST_CLEANUP_INTERVAL", default="3600"))

    # [Rate Limiting]
    RATE_LIMITERS_CONFIG: RateLimitersConfig | None = None

    # [Push notifications — Firebase Cloud Messaging, ADR 0007. Service-account credential, loaded per environment; see _load_firebase_credentials.]
    FIREBASE_CREDENTIALS_PATH: str | None = os.getenv(key="FIREBASE_CREDENTIALS_PATH")
    FIREBASE_CREDENTIALS: dict = {}

    # [Sentry]
    SENTRY_URL: str | None = None
    # Share of requests traced, from 0 to 1. Errors are reported at any rate.
    SENTRY_TRACES_SAMPLE_RATE: float = Field(default=0.0, ge=0, le=1)
    # Comma-separated Rooted origins that may receive trace headers, e.g. https://api.example.com
    SENTRY_TRACE_PROPAGATION_ORIGINS: str = ""

    # [YouVersion Platform API — bible dump and read-time fill]
    YVP_APP_KEY: str = os.getenv(key="YVP_APP_KEY", default="")

    # [Logging]
    SENSITIVE_PARAMS: set[str] = set(os.getenv(key="SENSITIVE_PARAMS", default="password,secret,api_key,yvp_app_key").split(","))

    @model_validator(mode="after")
    def _load_firebase_credentials(self) -> "Configuration":
        """
        Load the Firebase service-account credential from, in order:
        1) FIREBASE_CREDENTIALS_PATH env var (if provided)
        2) env/firebase_credentials.json
        3) /etc/secrets/firebase_credentials.json
        """
        if self.FIREBASE_CREDENTIALS:
            return self

        candidate_paths: list[str] = []
        if self.FIREBASE_CREDENTIALS_PATH:
            candidate_paths.append(self.FIREBASE_CREDENTIALS_PATH)

        project_dir = Path(__file__).resolve().parent.parent
        candidate_paths.extend([os.path.join(project_dir, "env/firebase_credentials.json"), "/etc/secrets/firebase_credentials.json"])

        for candidate_path in candidate_paths:
            try:
                firebase_credentials_path: Path = Path(candidate_path)
                if firebase_credentials_path.exists():
                    self.FIREBASE_CREDENTIALS = json.loads(firebase_credentials_path.read_text())
                    logger = logging.getLogger(self.APP_NAME)
                    logger.info(f"Firebase credentials loaded from {candidate_path}")
                    break
            except FileNotFoundError:
                continue
            except Exception as exc:
                logger = logging.getLogger(self.APP_NAME)
                logger.warning(f"Failed to load Firebase credentials from {candidate_path}: {exc}")

        if not self.FIREBASE_CREDENTIALS:
            logger = logging.getLogger(self.APP_NAME)
            logger.warning("Firebase credentials not found; push notifications and test passcodes are unavailable until configured")

        return self

    @model_validator(mode="after")
    def _load_rate_limiters_config(self) -> "Configuration":
        """
        Load rate limiters configuration from the YAML file, in order:
        1) RATE_LIMITERS_CONFIG_PATH env var (if provided)
        2) env/rate_limiters.yaml
        3) /etc/secrets/rate_limiters.yaml
        """
        if self.RATE_LIMITERS_CONFIG:
            return self

        candidate_paths: list[str] = []
        rate_limiters_config_path = os.getenv(key="RATE_LIMITERS_CONFIG_PATH")
        if rate_limiters_config_path:
            candidate_paths.append(rate_limiters_config_path)

        project_dir = Path(__file__).resolve().parent.parent
        candidate_paths.extend([os.path.join(project_dir, "env/rate_limiters.yaml"), "/etc/secrets/rate_limiters.yaml"])

        for candidate_path in candidate_paths:
            try:
                rate_limiters_path: Path = Path(candidate_path)
                if rate_limiters_path.exists():
                    config_dict = yaml.safe_load(rate_limiters_path.read_text())
                    self.RATE_LIMITERS_CONFIG = RateLimitersConfig(**config_dict)
                    logger = logging.getLogger(self.APP_NAME)
                    logger.info(f"Rate limiters config loaded from {candidate_path}")
                    break
            except FileNotFoundError:
                continue
            except Exception as exc:
                logger = logging.getLogger(self.APP_NAME)
                logger.warning(f"Failed to load rate limiters config from {candidate_path}: {exc}")

        if not self.RATE_LIMITERS_CONFIG:
            logger = logging.getLogger(self.APP_NAME)
            logger.warning("Rate limiters config not found, using default values")
            default_config_dict = {
                "default": {"short": {"times": 10, "seconds": 1}, "medium": {"times": 50, "seconds": 30}, "long": {"times": 1000, "seconds": 3600}},
                "read": {"short": {"times": 20, "seconds": 1}, "medium": {"times": 100, "seconds": 30}, "long": {"times": 1800, "seconds": 3600}},
                "write": {"short": {"times": 10, "seconds": 1}, "medium": {"times": 60, "seconds": 30}, "long": {"times": 1200, "seconds": 3600}},
            }
            self.RATE_LIMITERS_CONFIG = RateLimitersConfig(**default_config_dict)

        return self

    def review_identity(self, store: str) -> ReviewIdentity:
        if store == "apple":
            return ReviewIdentity(self.REVIEW_APPLE_AUTH_ID, self.REVIEW_APPLE_FELLOWSHIP_ID, self.REVIEW_APPLE_CODE)
        if store == "google":
            return ReviewIdentity(self.REVIEW_GOOGLE_AUTH_ID, self.REVIEW_GOOGLE_FELLOWSHIP_ID, self.REVIEW_GOOGLE_CODE)
        return ReviewIdentity("", "", SecretStr(""))

    @property
    def explicit_env(self) -> str | None:
        """ENV only when it was actually set; the "dev" default must not unlock test-only behavior (ADR 0016)."""
        return self.ENV if "ENV" in self.model_fields_set else None

    @property
    def is_prod(self) -> bool:
        return self.ENV.lower() == "prod"

    @property
    def is_dev(self) -> bool:
        return self.ENV.lower() not in ("prod", "stg")

    @property
    def google_admin_client_ids(self) -> list[str]:
        return [client_id.strip() for client_id in self.GOOGLE_ADMIN_CLIENT_IDS.split(",") if client_id.strip()]

    @property
    def google_app_client_ids(self) -> list[str]:
        return [client_id.strip() for client_id in self.GOOGLE_APP_CLIENT_IDS.split(",") if client_id.strip()]

    @property
    def apple_app_client_ids(self) -> list[str]:
        return [client_id.strip() for client_id in self.APPLE_APP_CLIENT_IDS.split(",") if client_id.strip()]

    @property
    def sentry_trace_propagation_origins(self) -> list[str]:
        return [origin.strip() for origin in self.SENTRY_TRACE_PROPAGATION_ORIGINS.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Configuration:
    return Configuration()


settings: Configuration = get_settings()
