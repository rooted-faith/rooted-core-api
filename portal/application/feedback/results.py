"""App feedback application results."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class FeedbackReceiptResult(BaseModel):
    id: UUID
    created_at: datetime
