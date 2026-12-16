"""
Bible application commands and queries.
"""

from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.bible.constants import MARK_COLLECTION_PAGE_SIZE_DEFAULT, MARK_COLLECTION_PAGE_SIZE_MAX, HighlightColor, MarkCollectionSort, VerseMarkKind


class ListVersionsQuery(BaseModel):
    """Filter for bible versions."""

    language: str | None = Field(default=None)


class SearchVersesCommand(BaseModel):
    """Verse full-text search."""

    q: str = Field(...)
    bible_version_id: UUID | None = Field(default=None)
    book_id: UUID | None = Field(default=None)
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class RefillChapterCommand(BaseModel):
    """Refill one filled chapter of an active Bible version."""

    youversion_bible_id: str = Field(...)
    book_code: str = Field(...)
    chapter: int = Field(..., ge=1)
    force: bool = Field(default=False, description="Refetch even when the chapter already has paragraph boundaries")


class ListLegacyChaptersQuery(BaseModel):
    """Find filled chapters that have no paragraph boundaries."""

    youversion_bible_id: str = Field(...)
    book_code: str | None = Field(default=None)


class ReadPassageQuery(BaseModel):
    """Resolve a version-independent Passage range in a chosen Bible version."""

    bible_version_id: UUID = Field(...)
    passage_start: str = Field(...)
    passage_end: str = Field(...)


class ChapterMarksQuery(BaseModel):
    """The caller's marks in one chapter of one Bible version."""

    youversion_bible_id: str = Field(...)
    book_code: str = Field(...)
    chapter: int = Field(..., ge=1)


class SaveBookmarkCommand(BaseModel):
    """Bookmark one verse of one Bible version."""

    youversion_bible_id: str = Field(...)
    passage_id: str = Field(...)


class SaveHighlightCommand(BaseModel):
    """Highlight one verse of one Bible version, or change its color."""

    youversion_bible_id: str = Field(...)
    passage_id: str = Field(...)
    color: HighlightColor = Field(...)


class RemoveMarkCommand(BaseModel):
    """Remove one kind of mark from one verse of one Bible version."""

    youversion_bible_id: str = Field(...)
    passage_id: str = Field(...)
    kind: VerseMarkKind = Field(...)


class MarkCollectionQuery(BaseModel):
    """One page of the caller's bookmarks or highlights."""

    kind: VerseMarkKind = Field(...)
    youversion_bible_id: str | None = Field(default=None, description="Omit to include every Bible version")
    sort: MarkCollectionSort = Field(default=MarkCollectionSort.ADDED)
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=MARK_COLLECTION_PAGE_SIZE_DEFAULT, ge=1, le=MARK_COLLECTION_PAGE_SIZE_MAX)
