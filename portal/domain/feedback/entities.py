"""App feedback domain entities."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from portal.domain.app_support.constants import AppPlatform
from portal.domain.feedback.constants import FeedbackCategory, FeedbackStatus


class Feedback(BaseModel):
    """One submission. Identity fields are snapshots: later profile edits or account deletion do not change them."""

    id: UUID
    category: FeedbackCategory
    content: str
    email: str | None
    user_id: UUID | None
    user_name: str | None
    app_version: str
    build_number: str
    platform: AppPlatform
    os_version: str
    device_model: str
    locale: str
    status: FeedbackStatus = FeedbackStatus.NEW
    created_at: datetime


class FeedbackRecord(Feedback):
    internal_note: str | None
    updated_by: UUID | None
    updated_at: datetime


class FeedbackAttachment(BaseModel):
    bucket: str
    key: str
