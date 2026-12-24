"""App feedback application commands."""

from pydantic import BaseModel, Field

from portal.domain.app_support.constants import AppPlatform
from portal.domain.feedback.constants import FeedbackCategory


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
