"""
Bible repository — SQLAlchemy-backed Scripture reads.
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from portal.domain.bible.constants import CONTINUES_KEY
from portal.domain.bible.entities import BibleBook, BibleChapter, BibleChapterAddress, BibleSearchHit, BibleSearchPage, BibleVerse, BibleVersion
from portal.libs.database import Session
from portal.models import BibleBook as BibleBookModel
from portal.models import BibleVerse as BibleVerseModel
from portal.models import BibleVersion as BibleVersionModel


class BibleRepository:
    """Implements BibleRepositoryPort via structural typing."""

    def __init__(self, session: Session):
        self._session = session

    async def fetch_active_versions(self, language: str | None = None) -> list[BibleVersion]:
        query = self._session.select(
            BibleVersionModel.id,
            BibleVersionModel.youversion_bible_id,
            BibleVersionModel.abbreviation,
            BibleVersionModel.title,
            BibleVersionModel.localized_title,
            BibleVersionModel.localized_abbreviation,
            BibleVersionModel.language_tag,
            BibleVersionModel.copyright,
            BibleVersionModel.promotional_content,
            BibleVersionModel.publisher_url,
            BibleVersionModel.is_active,
        ).where(BibleVersionModel.is_active.is_(True))

        if language:
            query = query.where(BibleVersionModel.language_tag.ilike(f"{language}%"))

        rows: list[BibleVersion] = await query.order_by(BibleVersionModel.language_tag, BibleVersionModel.youversion_bible_id).fetch(as_model=BibleVersion)
        return rows or []

    async def version_is_active(self, bible_version_id: UUID) -> bool:
        version_id = await (
            self._session.select(BibleVersionModel.id)
            .where(BibleVersionModel.id == bible_version_id)
            .where(BibleVersionModel.is_active == True)  # noqa: E712
            .fetchval()
        )
        return version_id is not None

    async def youversion_bible_id_is_active(self, youversion_bible_id: str) -> bool:
        return await self.find_active_version_id(youversion_bible_id) is not None

    async def find_active_version_id(self, youversion_bible_id: str) -> UUID | None:
        return await (
            self._session.select(BibleVersionModel.id)
            .where(BibleVersionModel.youversion_bible_id == youversion_bible_id)
            .where(BibleVersionModel.is_active == True)  # noqa: E712
            .fetchval()
        )

    async def find_version_id(self, youversion_bible_id: str) -> UUID | None:
        return await self._session.select(BibleVersionModel.id).where(BibleVersionModel.youversion_bible_id == youversion_bible_id).fetchval()

    async def fetch_books(self, bible_version_id: UUID) -> list[BibleBook]:
        rows: list[BibleBook] = await (
            self._session.select(
                BibleBookModel.id,
                BibleBookModel.book_code,
                BibleBookModel.title,
                BibleBookModel.full_title,
                BibleBookModel.abbreviation,
                BibleBookModel.canon,
                BibleBookModel.sequence,
                BibleBookModel.chapter_count,
            )
            .where(BibleBookModel.bible_version_id == bible_version_id)
            .order_by(BibleBookModel.sequence)
            .fetch(as_model=BibleBook)
        )
        return rows or []

    async def fetch_chapter(self, book_id: UUID, chapter: int) -> BibleChapter | None:
        book_with_version = await (
            self._session.select(
                BibleBookModel.id,
                BibleBookModel.book_code,
                BibleBookModel.title,
                BibleVersionModel.id.label("bible_version_id"),
                BibleVersionModel.youversion_bible_id,
                BibleVersionModel.localized_title.label("bible_title"),
            )
            .join(BibleVersionModel, BibleBookModel.bible_version_id == BibleVersionModel.id)
            .where(BibleBookModel.id == book_id)
            .where(BibleVersionModel.is_active == True)  # noqa: E712
            .fetchrow()
        )
        if not book_with_version:
            return None

        verse_rows = await (
            self._session.select(BibleVerseModel.passage_id, BibleVerseModel.verse, BibleVerseModel.verse_end, BibleVerseModel.lines)
            .where(BibleVerseModel.book_id == book_id)
            .where(BibleVerseModel.chapter == chapter)
            .order_by(BibleVerseModel.verse)
            .fetch()
        )
        verses = [BibleVerse.model_validate(row) for row in verse_rows or []]

        return BibleChapter(
            bible_version_id=book_with_version["bible_version_id"],
            youversion_bible_id=book_with_version["youversion_bible_id"],
            bible_title=book_with_version["bible_title"],
            book_id=book_with_version["id"],
            book_code=book_with_version["book_code"],
            book_name=book_with_version["title"],
            chapter=chapter,
            verses=verses,
        )

    async def find_book_id(self, bible_version_id: UUID, book_code: str) -> UUID | None:
        return await (
            self._session.select(BibleBookModel.id)
            .join(BibleVersionModel, BibleBookModel.bible_version_id == BibleVersionModel.id)
            .where(BibleVersionModel.id == bible_version_id)
            .where(BibleVersionModel.is_active == True)  # noqa: E712
            .where(BibleBookModel.book_code == book_code)
            .fetchval()
        )

    async def find_verse_id(self, bible_version_id: UUID, passage_id: str) -> UUID | None:
        return await (
            self._session.select(BibleVerseModel.id)
            .join(BibleBookModel, BibleVerseModel.book_id == BibleBookModel.id)
            .where(BibleBookModel.bible_version_id == bible_version_id)
            .where(BibleVerseModel.passage_id == passage_id)
            .fetchval()
        )

    async def write_chapter_fill(self, book_id: UUID, chapter: int, fills: list[dict[str, Any]]) -> None:
        if not fills:
            return

        rows = (
            sa.func.jsonb_to_recordset(sa.bindparam("fills", fills, type_=JSONB))
            .table_valued(sa.column("verse", sa.Integer), sa.column("verse_end", sa.Integer), sa.column("lines", JSONB), sa.column("search_text", sa.Text))
            .render_derived(name="fill", with_types=True)
        )
        await (
            self._session.update(BibleVerseModel)
            .values(verse_end=rows.c.verse_end, lines=rows.c.lines, search_text=rows.c.search_text)
            .where(BibleVerseModel.book_id == book_id)
            .where(BibleVerseModel.chapter == chapter)
            .where(BibleVerseModel.verse == rows.c.verse)
            .execute()
        )

    async def list_legacy_chapters(self, bible_version_id: UUID, book_code: str | None = None) -> list[BibleChapterAddress]:
        lacks_boundaries = sa.literal_column(f"""'$[*] ? (!exists(@."{CONTINUES_KEY}"))'::jsonpath""")
        rows: list[BibleChapterAddress] = await (
            self._session.select(BibleBookModel.book_code, BibleVerseModel.chapter)
            .join(BibleBookModel, BibleVerseModel.book_id == BibleBookModel.id)
            .where(BibleBookModel.bible_version_id == bible_version_id)
            .where(book_code is not None, lambda: BibleBookModel.book_code == book_code)
            .where(sa.func.jsonb_typeof(BibleVerseModel.lines) == "array")
            .where(sa.func.jsonb_path_exists(BibleVerseModel.lines, lacks_boundaries))
            .group_by(BibleBookModel.book_code, BibleBookModel.sequence, BibleVerseModel.chapter)
            .order_by(BibleBookModel.sequence, BibleVerseModel.chapter)
            .fetch(as_model=BibleChapterAddress)
        )
        return rows or []

    async def search_verses(self, q: str, bible_version_id: UUID | None, book_id: UUID | None, limit: int, offset: int) -> BibleSearchPage:
        return BibleSearchPage(results=[], total=0, limit=limit, offset=offset)
