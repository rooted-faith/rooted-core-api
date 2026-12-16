"""PostgreSQL persistence for private Bookmarks and Verse highlights (ROO-258).

Each owner/verse/kind has one row for good. Removing, re-adding, and restoring are single statements on that row, so
racing requests serialize on it and can never leave two marks.
"""

from datetime import datetime
from uuid import UUID, uuid4, uuid7

import sqlalchemy as sa
from pydantic import BaseModel

from portal.domain.bible.constants import CANONICAL_BOOK_CODES, HighlightColor, MarkCollectionSort, VerseMarkKind
from portal.domain.bible.entities import LatestCollectedVerse, VerseMark, VerseMarkCollectionItem
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models.bible import BibleBook, BibleVerse, BibleVersion
from portal.models.bible import BibleVerseMark as VerseMarkRow


class VerseMarkRepository:
    """Implements VerseMarkRepositoryPort via structural typing."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _select_active(self, user_id: UUID):
        return (
            self._session.select(
                VerseMarkRow.id,
                VerseMarkRow.kind,
                BibleVersion.youversion_bible_id,
                BibleVerse.passage_id,
                BibleBook.book_code,
                BibleVerse.chapter,
                BibleVerse.verse,
                VerseMarkRow.color,
                VerseMarkRow.created_at,
            )
            .select_from(VerseMarkRow)
            .join(BibleVerse, BibleVerse.id == VerseMarkRow.verse_id)
            .join(BibleBook, BibleBook.id == BibleVerse.book_id)
            .join(BibleVersion, BibleVersion.id == BibleBook.bible_version_id)
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.removed_at.is_(None))
        )

    async def list_for_chapter(self, *, user_id: UUID, book_id: UUID, chapter: int) -> list[VerseMark]:
        marks = await (
            self._select_active(user_id)
            .where(BibleVerse.book_id == book_id)
            .where(BibleVerse.chapter == chapter)
            .order_by(BibleVerse.verse, VerseMarkRow.kind)
            .fetch(as_model=VerseMark)
        )
        return marks or []

    async def save(self, *, user_id: UUID, verse_id: UUID, kind: VerseMarkKind, color: HighlightColor | None, now: datetime) -> VerseMark:
        insert = self._session.insert(VerseMarkRow).values(
            id=uuid7(), user_id=user_id, verse_id=verse_id, kind=kind.value, color=color.value if color is not None else None, created_at=now, updated_at=now
        )
        await insert.on_conflict_do_update(
            index_elements=[VerseMarkRow.user_id, VerseMarkRow.verse_id, VerseMarkRow.kind],
            set_={
                "color": sa.literal_column("excluded.color"),
                "created_at": sa.case((VerseMarkRow.removed_at.is_(None), VerseMarkRow.created_at), else_=sa.literal_column("excluded.created_at")),
                "updated_at": sa.literal_column("excluded.updated_at"),
                "removed_at": sa.null(),
                "receipt_id": sa.null(),
            },
        ).execute()
        # The write above holds the row lock, so nothing can remove the mark before it is read back.
        saved = await self._select_active(user_id).where(VerseMarkRow.verse_id == verse_id).where(VerseMarkRow.kind == kind.value).fetchrow(as_model=VerseMark)
        if saved is None:
            raise RuntimeError(f"Saved {kind.value} on verse={verse_id} for user={user_id} could not be read back")
        return saved

    async def remove(self, *, user_id: UUID, youversion_bible_id: str, passage_id: str, kind: VerseMarkKind, now: datetime) -> UUID | None:
        receipt_id = uuid4()
        verse_id = (
            sa.select(BibleVerse.id)
            .join(BibleBook, BibleBook.id == BibleVerse.book_id)
            .join(BibleVersion, BibleVersion.id == BibleBook.bible_version_id)
            .where(BibleVersion.youversion_bible_id == youversion_bible_id, BibleVerse.passage_id == passage_id)
        )
        result = await (
            self._session.update(VerseMarkRow)
            .values(removed_at=now, receipt_id=receipt_id, updated_at=now)
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.verse_id.in_(verse_id))
            .where(VerseMarkRow.kind == kind.value)
            .where(VerseMarkRow.removed_at.is_(None))
            .execute()
        )
        return receipt_id if affected_rows(result) > 0 else None

    async def restore(self, *, user_id: UUID, receipt_id: UUID, removed_since: datetime, now: datetime) -> VerseMark | None:
        result = await (
            self._session.update(VerseMarkRow)
            .values(removed_at=None, updated_at=now)
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.receipt_id == receipt_id)
            .where(VerseMarkRow.removed_at >= removed_since)
            .execute()
        )
        if affected_rows(result) < 1:
            return None
        return await self.get_active_by_receipt(user_id=user_id, receipt_id=receipt_id)

    async def get_active_by_receipt(self, *, user_id: UUID, receipt_id: UUID) -> VerseMark | None:
        return await self._select_active(user_id).where(VerseMarkRow.receipt_id == receipt_id).fetchrow(as_model=VerseMark)

    def _collection(self, user_id: UUID, kind: VerseMarkKind, version_id: UUID | None):
        query = (
            self._session.select(
                VerseMarkRow.id,
                VerseMarkRow.kind,
                BibleVersion.youversion_bible_id,
                BibleVersion.abbreviation,
                BibleVersion.localized_abbreviation,
                BibleVersion.title,
                BibleVersion.localized_title,
                BibleVersion.language_tag,
                BibleVersion.is_active,
                BibleVerse.passage_id,
                BibleBook.book_code,
                BibleBook.title.label("book_title"),
                BibleVerse.chapter,
                BibleVerse.verse,
                BibleVerse.search_text.label("preview"),
                VerseMarkRow.color,
                VerseMarkRow.created_at,
            )
            .select_from(VerseMarkRow)
            .join(BibleVerse, BibleVerse.id == VerseMarkRow.verse_id)
            .join(BibleBook, BibleBook.id == BibleVerse.book_id)
            .join(BibleVersion, BibleVersion.id == BibleBook.bible_version_id)
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.removed_at.is_(None))
            .where(VerseMarkRow.kind == kind.value)
        )
        if version_id is not None:
            query = query.where(BibleVersion.id == version_id)
        return query

    async def list_collection(
        self, *, user_id: UUID, kind: VerseMarkKind, version_id: UUID | None, sort: MarkCollectionSort, page: int, page_size: int
    ) -> tuple[list[VerseMarkCollectionItem], int]:
        # Book code, not catalog sequence: sequence is an import timestamp and can place another edition's book in between.
        order = (
            [_canonical_book_rank(), BibleBook.book_code, BibleVerse.chapter, BibleVerse.verse, BibleVersion.youversion_bible_id, VerseMarkRow.id]
            if sort == MarkCollectionSort.SCRIPTURE
            else [VerseMarkRow.created_at.desc(), VerseMarkRow.id.desc()]
        )
        items, total = await (
            self._collection(user_id, kind, version_id).order_by(order).limit(page_size).offset(page * page_size).fetchpages(as_model=VerseMarkCollectionItem)
        )
        return items or [], int(total or 0)

    async def count_active(self, *, user_id: UUID) -> tuple[int, int]:
        counts = await (
            self._session.select(
                sa.func.count().filter(VerseMarkRow.kind == VerseMarkKind.BOOKMARK.value).label("bookmark_count"),
                sa.func.count().filter(VerseMarkRow.kind == VerseMarkKind.HIGHLIGHT.value).label("highlight_count"),
            )
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.removed_at.is_(None))
            .fetchrow(as_model=_ActiveCounts)
        )
        if counts is None:
            return 0, 0
        return counts.bookmark_count, counts.highlight_count

    async def latest_collected(self, *, user_id: UUID) -> LatestCollectedVerse | None:
        chosen = (
            sa.select(VerseMarkRow.verse_id.label("verse_id"), sa.func.max(VerseMarkRow.created_at).label("collected_at"))
            .where(VerseMarkRow.user_id == user_id)
            .where(VerseMarkRow.removed_at.is_(None))
            .group_by(VerseMarkRow.verse_id)
            .subquery("chosen")
        )
        # Same added time: the lower public version id, then passage id. Removal never writes a new added time.
        return await self._session.fetchrow(
            sa.select(
                BibleVersion.youversion_bible_id,
                BibleVersion.abbreviation,
                BibleVersion.localized_abbreviation,
                BibleVersion.title,
                BibleVersion.localized_title,
                BibleVersion.language_tag,
                BibleVersion.is_active,
                BibleVerse.passage_id,
                BibleBook.book_code,
                BibleBook.title.label("book_title"),
                BibleVerse.chapter,
                BibleVerse.verse,
                BibleVerse.search_text.label("preview"),
                chosen.c.collected_at,
            )
            .select_from(chosen)
            .join(BibleVerse, BibleVerse.id == chosen.c.verse_id)
            .join(BibleBook, BibleBook.id == BibleVerse.book_id)
            .join(BibleVersion, BibleVersion.id == BibleBook.bible_version_id)
            .order_by(chosen.c.collected_at.desc(), BibleVersion.youversion_bible_id, BibleVerse.passage_id)
            .limit(1),
            as_model=LatestCollectedVerse,
        )


def _canonical_book_rank():
    # Inline the positions. Bound integers are typed as text beside book_code, and asyncpg rejects them.
    return sa.case(
        *((BibleBook.book_code == code, sa.literal_column(str(index))) for index, code in enumerate(CANONICAL_BOOK_CODES)),
        else_=sa.literal_column(str(len(CANONICAL_BOOK_CODES))),
    )


class _ActiveCounts(BaseModel):
    bookmark_count: int
    highlight_count: int
