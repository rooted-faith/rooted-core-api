"""App feedback application commands."""

from pydantic import BaseModel, Field

from portal.domain.app_support.constants import AppPlatform
from portal.domain.feedback.constants import FeedbackCategory, FeedbackStatus


class SubmitFeedbackCommand(BaseModel):
    category: FeedbackCategory
    content: str
    email: str | None = None
    app_version: str
    build_number: str
    platform: AppPlatform
    os_version: str
    device_model: str
    locale: str
    images: list[bytes] = Field(default_factory=list, repr=False)


class FeedbackListQuery(BaseModel):
    keyword: str | None
    category: FeedbackCategory | None
    status: FeedbackStatus | None
    page: int
    page_size: int


class UpdateFeedbackCommand(BaseModel):
    status: FeedbackStatus | None = None
    internal_note: str | None = None
