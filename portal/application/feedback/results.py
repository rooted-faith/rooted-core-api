"""App feedback application results."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from portal.domain.feedback.constants import FeedbackCategory, FeedbackStatus
from portal.domain.feedback.entities import FeedbackRecord


class FeedbackReceiptResult(BaseModel):
    id: UUID
    created_at: datetime


class FeedbackItemResult(BaseModel):
    id: UUID
    category: FeedbackCategory
    status: FeedbackStatus
    content: str
    user_name: str | None
    email: str | None
    created_at: datetime
    updated_at: datetime


class FeedbackPageResult(BaseModel):
    items: list[FeedbackItemResult]
    page: int
    page_size: int
    total: int
    total_pages: int


class FeedbackAttachmentResult(BaseModel):
    signed_url: str | None


class FeedbackDetailResult(FeedbackRecord):
    attachments: list[FeedbackAttachmentResult]
