"""Application results for Private Journal."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field


class DiaryResult(BaseModel):
    id: UUID
    date: date
    title: str
    body: str
    created_at: datetime
    updated_at: datetime


class DiaryPageResult(BaseModel):
    items: list[DiaryResult] = Field(default_factory=list)
    page: int
    page_size: int
    total: int
    total_pages: int
