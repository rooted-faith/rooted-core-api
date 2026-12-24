"""Support queue for App feedback (ROO-376)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from portal.application.common.query_models import PaginationBaseResponseModel
from portal.domain.app_support.constants import AppPlatform
from portal.domain.feedback.constants import FeedbackCategory, FeedbackStatus


class AdminFeedbackQuery(BaseModel):
    keyword: str | None = None
    category: FeedbackCategory | None = None
    status: FeedbackStatus | None = None
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=20, ge=1, le=100)


class AdminFeedbackItem(BaseModel):
    id: UUID
    category: FeedbackCategory
    status: FeedbackStatus
    content: str
    user_name: str | None = Field(serialization_alias="userName")
    email: str | None
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class AdminFeedbackPages(PaginationBaseResponseModel):
    total_pages: int = Field(serialization_alias="totalPages")
    items: list[AdminFeedbackItem] = Field(default_factory=list)


class AdminFeedbackAttachment(BaseModel):
    signed_url: str | None = Field(serialization_alias="signedUrl")


class AdminFeedbackDetail(AdminFeedbackItem):
    user_id: UUID | None = Field(serialization_alias="userId")
    app_version: str = Field(serialization_alias="appVersion")
    build_number: str = Field(serialization_alias="buildNumber")
    platform: AppPlatform
    os_version: str = Field(serialization_alias="osVersion")
    device_model: str = Field(serialization_alias="deviceModel")
    locale: str
    internal_note: str | None = Field(serialization_alias="internalNote")
    updated_by: UUID | None = Field(serialization_alias="updatedBy")
    attachments: list[AdminFeedbackAttachment]


class AdminFeedbackUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 1})

    # None represents omission internally. Explicit null is only valid for the note.
    status: FeedbackStatus | SkipJsonSchema[None] = Field(default_factory=lambda: None)
    internal_note: str | None = Field(default=None, description="Send null to clear the note. Omit to keep it.")

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide status or internal_note")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Status cannot be null")
        return self
