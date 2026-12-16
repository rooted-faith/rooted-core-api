"""
Bible domain read models (snake_case).
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.bible.constants import HighlightColor, VerseMarkKind
from portal.domain.common.mixins import UUIDBaseModel


class BibleVersion(UUIDBaseModel):
    """Bible translation metadata."""

    youversion_bible_id: str = Field(...)
    abbreviation: str = Field(...)
    title: str = Field(...)
    localized_title: str = Field(...)
    localized_abbreviation: str | None = Field(default=None)
    language_tag: str = Field(...)
    copyright: str | None = Field(default=None)
    promotional_content: str | None = Field(default=None)
    publisher_url: str | None = Field(default=None)
    is_active: bool = Field(...)


class BibleBook(UUIDBaseModel):
    """Book metadata within a version."""

    book_code: str = Field(...)
    title: str = Field(...)
    full_title: str | None = Field(default=None)
    abbreviation: str | None = Field(default=None)
    canon: str = Field(...)
    sequence: float = Field(...)
    chapter_count: int = Field(...)


class BibleVerse(BaseModel):
    """Single verse line."""

    passage_id: str = Field(...)
    verse: int = Field(...)
    verse_end: int | None = Field(default=None)
    lines: list[dict[str, Any]] | None = Field(default=None)


class BibleChapter(BaseModel):
    """Chapter with verses."""

    bible_version_id: UUID = Field(...)
    youversion_bible_id: str = Field(...)
    bible_title: str = Field(...)
    book_id: UUID = Field(...)
    book_code: str = Field(...)
    book_name: str = Field(...)
    chapter: int = Field(...)
    verses: list[BibleVerse] = Field(default_factory=list)


class BibleChapterAddress(BaseModel):
    """Address of one chapter within a version."""

    book_code: str = Field(...)
    chapter: int = Field(...)


class BibleSearchHit(BaseModel):
    """Single search hit."""

    bible_version_id: UUID = Field(...)
    youversion_bible_id: str = Field(...)
    bible_title: str = Field(...)
    book_id: UUID = Field(...)
    book_code: str = Field(...)
    book_name: str = Field(...)
    chapter: int = Field(...)
    verse: int = Field(...)
    content: str = Field(...)
    highlight: str | None = Field(default=None)


class BibleSearchPage(BaseModel):
    """Paginated search results."""

    results: list[BibleSearchHit] = Field(default_factory=list)
    total: int = Field(default=0)
    limit: int = Field(...)
    offset: int = Field(...)


class BiblePassage(BaseModel):
    """A resolved, version-specific verse range."""

    start: str = Field(...)
    end: str = Field(...)
    ref: str = Field(...)
    verses: list[BibleVerse] = Field(default_factory=list)


class VerseMark(UUIDBaseModel):
    """An End user's active Bookmark or Verse highlight on one verse of one Bible version."""

    kind: VerseMarkKind = Field(...)
    youversion_bible_id: str = Field(...)
    passage_id: str = Field(...)
    book_code: str = Field(...)
    chapter: int = Field(...)
    verse: int = Field(...)
    color: HighlightColor | None = Field(default=None, description="Set on highlights only")
    created_at: datetime = Field(..., description="When the mark was first added; kept by recoloring and restoring")


class VerseMarkCollectionItem(UUIDBaseModel):
    """One active mark in a collection, with the version and Scripture it was saved against."""

    kind: VerseMarkKind = Field(...)
    youversion_bible_id: str = Field(...)
    abbreviation: str = Field(...)
    localized_abbreviation: str | None = Field(default=None)
    title: str = Field(...)
    localized_title: str = Field(...)
    language_tag: str = Field(...)
    is_active: bool = Field(...)
    passage_id: str = Field(...)
    book_code: str = Field(...)
    book_title: str = Field(...)
    chapter: int = Field(...)
    verse: int = Field(...)
    preview: str | None = Field(default=None, description="That version's verse text; null until the chapter has been filled")
    color: HighlightColor | None = Field(default=None, description="Set on highlights only")
    created_at: datetime = Field(..., description="When the mark was first added; kept by recoloring and restoring")


class LatestCollectedVerse(BaseModel):
    """The most recently collected verse across active bookmarks and highlights.

    One address per owner, version, and verse. `collected_at` is the latest original added time among its active marks.
    """

    youversion_bible_id: str = Field(...)
    abbreviation: str = Field(...)
    localized_abbreviation: str | None = Field(default=None)
    title: str = Field(...)
    localized_title: str = Field(...)
    language_tag: str = Field(...)
    is_active: bool = Field(...)
    passage_id: str = Field(...)
    book_code: str = Field(...)
    book_title: str = Field(...)
    chapter: int = Field(...)
    verse: int = Field(...)
    preview: str | None = Field(default=None)
    collected_at: datetime = Field(...)
