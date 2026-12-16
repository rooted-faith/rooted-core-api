"""PostgreSQL persistence for private Bookmarks and Verse highlights (ROO-258).

Each owner/verse/kind has one row for good. Removing, re-adding, and restoring are single statements on that row, so
racing requests serialize on it and can never leave two marks.
"""

from datetime import datetime
from uuid import UUID, uuid4, uuid7

import sqlalchemy as sa

from portal.domain.bible.constants import HighlightColor, VerseMarkKind
from portal.domain.bible.entities import VerseMark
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
