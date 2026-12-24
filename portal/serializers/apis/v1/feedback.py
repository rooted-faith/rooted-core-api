"""App feedback API serializers (ROO-374)."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import UploadFile
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from portal.domain.app_support.constants import AppPlatform
from portal.domain.feedback.constants import FEEDBACK_CONTENT_MAX_LENGTH, FeedbackCategory
from portal.serializers.apis.v1.auth import EndUserOtpEmail

# PostgreSQL text cannot hold NUL.
_WITHOUT_NUL = r"^[^\x00]*$"


def _text(max_length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length, pattern=_WITHOUT_NUL)


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


class SubmitFeedbackRequest(BaseModel):
    """One multipart submission. Identity comes from the access token, never from these fields."""

    model_config = ConfigDict(extra="forbid")

    category: FeedbackCategory = Field(..., description="problem | suggestion | content_error | other")
    content: Annotated[str, _text(FEEDBACK_CONTENT_MAX_LENGTH)] = Field(..., description="1-2000 characters after trimming")
    email: Annotated[EndUserOtpEmail | None, BeforeValidator(_blank_to_none)] = Field(default=None, description="Contact email; omit or leave blank for none")
    app_version: Annotated[str, _text(32)] = Field(..., description="Installed App version, such as 1.2.0")
    build_number: Annotated[str, _text(32)] = Field(..., description="Installed App build, such as 128")
    platform: AppPlatform = Field(..., description="ios | android")
    os_version: Annotated[str, _text(64)] = Field(..., description="Operating system version")
    device_model: Annotated[str, _text(128)] = Field(..., description="Device model")
    locale: Annotated[str, _text(35)] = Field(..., description="App locale, such as zh-TW")
    images: list[UploadFile] = Field(default_factory=list, description="Up to 3 JPEG, PNG, or WebP images in display order; 2 MB and 2048 px per side each")


class FeedbackReceiptResponse(BaseModel):
    id: UUID
    created_at: datetime = Field(..., serialization_alias="createdAt")
