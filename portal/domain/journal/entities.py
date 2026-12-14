"""Domain entities for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel


class DiaryEntry(BaseModel):
    id: UUID
    user_id: UUID
    date: date
    title: str
    body: str
    created_at: datetime
    updated_at: datetime
