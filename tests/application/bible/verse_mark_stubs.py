"""In-memory ports for Bible mark tests; real storage behavior is covered by test_verse_mark_repository.py."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from portal.domain.bible.constants import HighlightColor, VerseMarkKind
from portal.domain.bible.entities import VerseMark


class StubBibleCatalog:
    """Two active versions and a retired one, each with John 3:16, John 3:17, and the merged verse John 3:18-19 addressed as 18."""

    ACTIVE = ("111", "1392")
    RETIRED = "113"
    VERSES = (16, 17, 18)

    def __init__(self) -> None:
        self.version_ids = {bible_id: uuid4() for bible_id in (*self.ACTIVE, self.RETIRED)}
        self.book_ids = {bible_id: uuid4() for bible_id in self.version_ids}
        self.verses = {uuid4(): (bible_id, verse) for bible_id in self.version_ids for verse in self.VERSES}

    async def find_active_version_id(self, youversion_bible_id: str) -> UUID | None:
        return self.version_ids[youversion_bible_id] if youversion_bible_id in self.ACTIVE else None

    async def find_book_id(self, bible_version_id: UUID, book_code: str) -> UUID | None:
        return next((self.book_ids[key] for key, value in self.version_ids.items() if value == bible_version_id and book_code == "JHN"), None)

    async def find_verse_id(self, bible_version_id: UUID, passage_id: str) -> UUID | None:
        for verse_id, (bible_id, verse) in self.verses.items():
            if self.version_ids[bible_id] == bible_version_id and passage_id == f"JHN.3.{verse}":
                return verse_id
        return None


@dataclass
class _Row:
    id: UUID
    color: HighlightColor | None
    created_at: datetime
    removed_at: datetime | None = None
    receipt_id: UUID | None = None


class StubVerseMarkRepository:
    def __init__(self, catalog: StubBibleCatalog) -> None:
        self._catalog = catalog
        self.rows: dict[tuple[UUID, UUID, VerseMarkKind], _Row] = {}

    def _mark(self, key: tuple[UUID, UUID, VerseMarkKind]) -> VerseMark:
        bible_id, verse = self._catalog.verses[key[1]]
        row = self.rows[key]
        return VerseMark(
            id=row.id,
            kind=key[2],
            youversion_bible_id=bible_id,
            passage_id=f"JHN.3.{verse}",
            book_code="JHN",
            chapter=3,
            verse=verse,
            color=row.color,
            created_at=row.created_at,
        )

    def seed_retired(self, *, user_id: UUID, kind: VerseMarkKind, now: datetime) -> None:
        verse_id = next(key for key, value in self._catalog.verses.items() if value == (self._catalog.RETIRED, 16))
        self.rows[(user_id, verse_id, kind)] = _Row(id=uuid4(), color=None, created_at=now)

    async def list_for_chapter(self, *, user_id: UUID, book_id: UUID, chapter: int) -> list[VerseMark]:
        marks = [
            self._mark(key)
            for key, row in self.rows.items()
            if key[0] == user_id and row.removed_at is None and self._catalog.book_ids[self._catalog.verses[key[1]][0]] == book_id and chapter == 3
        ]
        return sorted(marks, key=lambda mark: (mark.verse, mark.kind))

    async def save(self, *, user_id: UUID, verse_id: UUID, kind: VerseMarkKind, color: HighlightColor | None, now: datetime) -> VerseMark:
        key = (user_id, verse_id, kind)
        row = self.rows.get(key)
        created_at = row.created_at if row is not None and row.removed_at is None else now
        self.rows[key] = _Row(id=row.id if row is not None else uuid4(), color=color, created_at=created_at)
        return self._mark(key)

    async def remove(self, *, user_id: UUID, youversion_bible_id: str, passage_id: str, kind: VerseMarkKind, now: datetime) -> UUID | None:
        for key, row in self.rows.items():
            mark = self._mark(key)
            if key[0] == user_id and row.removed_at is None and (mark.youversion_bible_id, mark.passage_id, kind) == (youversion_bible_id, passage_id, key[2]):
                row.removed_at, row.receipt_id = now, uuid4()
                return row.receipt_id
        return None

    async def restore(self, *, user_id: UUID, receipt_id: UUID, removed_since: datetime, now: datetime) -> VerseMark | None:
        for key, row in self.rows.items():
            if key[0] == user_id and row.receipt_id == receipt_id and row.removed_at is not None and row.removed_at >= removed_since:
                row.removed_at = None
                return self._mark(key)
        return None

    async def get_active_by_receipt(self, *, user_id: UUID, receipt_id: UUID) -> VerseMark | None:
        return next((self._mark(key) for key, row in self.rows.items() if key[0] == user_id and row.receipt_id == receipt_id and row.removed_at is None), None)
