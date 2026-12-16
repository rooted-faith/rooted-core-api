"""Private Bible mark API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.domain.bible.constants import HighlightColor, VerseMarkKind


class SaveBookmarkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    youversion_bible_id: str = Field(..., min_length=1, max_length=20, description="Public Bible version identifier, e.g. '1392'")
    passage_id: str = Field(..., min_length=1, max_length=50, description="passageId of the verse as the chapter read returns it, e.g. 'JHN.3.16'")


class SaveHighlightRequest(SaveBookmarkRequest):
    color: HighlightColor


class RestoreMarkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receipt_id: UUID


class VerseMarkResponse(BaseModel):
    id: UUID
    kind: VerseMarkKind
    youversion_bible_id: str = Field(..., serialization_alias="youversionBibleId")
    passage_id: str = Field(..., serialization_alias="passageId")
    book_code: str = Field(..., serialization_alias="bookCode")
    chapter: int
    verse: int
    color: HighlightColor | None = Field(default=None, description="Null on a bookmark")
    created_at: datetime = Field(..., serialization_alias="createdAt", description="When the mark was first added; recoloring and restoring keep it")


class ChapterMarksResponse(BaseModel):
    youversion_bible_id: str = Field(..., serialization_alias="youversionBibleId")
    book_code: str = Field(..., serialization_alias="bookCode")
    chapter: int
    marks: list[VerseMarkResponse] = Field(default_factory=list)


class MarkRemovalResponse(BaseModel):
    receipt_id: UUID = Field(..., serialization_alias="receiptId")
    undo_window_seconds: int = Field(..., serialization_alias="undoWindowSeconds")
