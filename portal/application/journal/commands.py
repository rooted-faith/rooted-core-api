"""Application commands and queries for Private Journal."""

import datetime

from pydantic import BaseModel, Field

from portal.domain.journal.constants import DIARY_PAGE_SIZE_DEFAULT, DIARY_PAGE_SIZE_MAX


class CreateDiaryCommand(BaseModel):
    title: str
    body: str
    date: datetime.date | None = None


class UpdateDiaryCommand(BaseModel):
    title: str | None = None
    body: str | None = None
    date: datetime.date | None = None
    fields_set: frozenset[str] = Field(default_factory=frozenset)


class DiaryListQuery(BaseModel):
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=DIARY_PAGE_SIZE_DEFAULT, ge=1, le=DIARY_PAGE_SIZE_MAX)
