"""
Bible application results — aliases of domain read models.
"""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.bible.entities import (
    BibleBook,
    BibleChapter,
    BiblePassage,
    BibleSearchHit,
    BibleSearchPage,
    BibleVerse,
    BibleVersion,
    LatestCollectedVerse,
    VerseMark,
    VerseMarkCollectionItem,
)

BibleVersionResult = BibleVersion
BibleBookResult = BibleBook
BibleVerseResult = BibleVerse
BibleChapterResult = BibleChapter
BibleSearchHitResult = BibleSearchHit
BibleSearchPageResult = BibleSearchPage
BiblePassageResult = BiblePassage
VerseMarkResult = VerseMark


class BibleVersionListResult(BaseModel):
    versions: list[BibleVersionResult] = Field(default_factory=list)


class BibleBookListResult(BaseModel):
    old_testament: list[BibleBookResult] = Field(default_factory=list)
    new_testament: list[BibleBookResult] = Field(default_factory=list)


class ChapterRefillOutcome(StrEnum):
    UPGRADED = "upgraded"
    ALREADY_UPGRADED = "already_upgraded"
    UNFILLED = "unfilled"


class ChapterMarksResult(BaseModel):
    youversion_bible_id: str = Field(...)
    book_code: str = Field(...)
    chapter: int = Field(...)
    marks: list[VerseMarkResult] = Field(default_factory=list)


class MarkRemovalResult(BaseModel):
    """Proof of one removal, letting its owner undo exactly that removal."""

    receipt_id: UUID = Field(...)
    undo_window_seconds: int = Field(...)


class MarkCollectionPageResult(BaseModel):
    """One page of a Bookmark or Verse highlight collection. `total` is the filtered count."""

    items: list[VerseMarkCollectionItem] = Field(default_factory=list)
    page: int = Field(...)
    page_size: int = Field(...)
    total: int = Field(...)
    total_pages: int = Field(...)


class MarkCollectionSummaryResult(BaseModel):
    """Home-tile counts across every version, and the latest collected verse."""

    bookmark_count: int = Field(...)
    highlight_count: int = Field(...)
    latest: LatestCollectedVerse | None = Field(default=None)


__all__ = [
    "ChapterMarksResult",
    "ChapterRefillOutcome",
    "MarkCollectionPageResult",
    "MarkCollectionSummaryResult",
    "MarkRemovalResult",
    "VerseMarkResult",
    "BibleVersionResult",
    "BibleVersionListResult",
    "BibleBookResult",
    "BibleBookListResult",
    "BibleVerseResult",
    "BibleChapterResult",
    "BibleSearchHitResult",
    "BibleSearchPageResult",
    "BiblePassageResult",
]
