"""
Bible repository port.
"""

from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from portal.domain.bible.constants import HighlightColor, MarkCollectionSort, VerseMarkKind
from portal.domain.bible.entities import (
    BibleBook,
    BibleChapter,
    BibleChapterAddress,
    BibleSearchPage,
    BibleVersion,
    LatestCollectedVerse,
    VerseMark,
    VerseMarkCollectionItem,
)


class BibleRepositoryPort(Protocol):
    """Persistence port for Scripture reader reads."""

    async def fetch_active_versions(self, language: str | None = None) -> list[BibleVersion]:
        """List active bible versions, optionally filtered by language tag prefix."""

    async def version_is_active(self, bible_version_id: UUID) -> bool:
        """Return True when the version exists and is active."""

    async def youversion_bible_id_is_active(self, youversion_bible_id: str) -> bool:
        """Return True when the active catalog contains this licensed YouVersion Bible ID."""

    async def find_active_version_id(self, youversion_bible_id: str) -> UUID | None:
        """Resolve an active Bible version from its public YouVersion Bible id."""

    async def find_version_id(self, youversion_bible_id: str) -> UUID | None:
        """Resolve a catalog Bible version, retired ones included, from its public YouVersion Bible id."""

    async def fetch_books(self, bible_version_id: UUID) -> list[BibleBook]:
        """List books for a version ordered by sequence."""

    async def fetch_chapter(self, book_id: UUID, chapter: int) -> BibleChapter | None:
        """Load chapter metadata and verses; None when book or version missing."""

    async def find_book_id(self, bible_version_id: UUID, book_code: str) -> UUID | None:
        """Resolve a version-specific book id from a version-independent book code; None when not found or version inactive."""

    async def find_verse_id(self, bible_version_id: UUID, passage_id: str) -> UUID | None:
        """Resolve one addressable verse of a version; None for a malformed address or a number merged into another verse."""

    async def write_chapter_fill(self, book_id: UUID, chapter: int, fills: list[dict[str, Any]]) -> None:
        """Persist parsed verse bodies for one chapter (all-or-nothing)."""

    async def list_legacy_chapters(self, bible_version_id: UUID, book_code: str | None = None) -> list[BibleChapterAddress]:
        """List chapters holding filled verse bodies without paragraph boundaries, in catalog order."""

    async def search_verses(self, q: str, bible_version_id: UUID | None, book_id: UUID | None, limit: int, offset: int) -> BibleSearchPage:
        """Search verse content with optional filters."""


class VerseMarkRepositoryPort(Protocol):
    """Persistence port for Bookmarks and Verse highlights; every method is scoped to one End user."""

    async def list_for_chapter(self, *, user_id: UUID, book_id: UUID, chapter: int) -> list[VerseMark]:
        """List active marks in one chapter of one version, in verse order."""

    async def save(self, *, user_id: UUID, verse_id: UUID, kind: VerseMarkKind, color: HighlightColor | None, now: datetime) -> VerseMark:
        """Add the mark, or recolor the active one keeping its creation time. Adding over a removed mark starts a new one and voids its receipt."""

    async def remove(self, *, user_id: UUID, youversion_bible_id: str, passage_id: str, kind: VerseMarkKind, now: datetime) -> UUID | None:
        """Remove one active mark and return its restoration receipt id; None when there is no such active mark."""

    async def restore(self, *, user_id: UUID, receipt_id: UUID, removed_since: datetime, now: datetime) -> VerseMark | None:
        """Reactivate the exact mark removed under this receipt; None when the receipt is unknown, used, voided, or older than removed_since."""

    async def get_active_by_receipt(self, *, user_id: UUID, receipt_id: UUID) -> VerseMark | None:
        """Return the mark this receipt already restored, while it is unchanged since."""

    async def list_collection(
        self, *, user_id: UUID, kind: VerseMarkKind, version_id: UUID | None, sort: MarkCollectionSort, page: int, page_size: int
    ) -> tuple[list[VerseMarkCollectionItem], int]:
        """List one kind of active mark. `version_id` None means every version. The total is the filtered count."""

    async def count_active(self, *, user_id: UUID) -> tuple[int, int]:
        """Count active bookmarks and highlights across every version."""

    async def latest_collected(self, *, user_id: UUID) -> LatestCollectedVerse | None:
        """The active address whose newest original added time is latest. None when the caller has no active mark."""


class YouVersionPort(Protocol):
    """YouVersion Platform API for bible metadata, the Bible index, and chapter HTML."""

    async def get_bible_metadata(self, bible_id: str) -> dict[str, Any]:
        """GET /v1/bibles/{id}."""

    async def get_bible_index(self, bible_id: str) -> dict[str, Any]:
        """GET /v1/bibles/{id}/index."""

    async def get_chapter_passage(self, bible_id: str, chapter_usfm: str) -> dict[str, Any]:
        """GET /v1/bibles/{id}/passages/{BOOK.CHAPTER} as HTML with headings and notes."""
