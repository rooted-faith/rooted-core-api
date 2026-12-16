"""In-memory ports for Bible mark tests; real storage behavior is covered by test_verse_mark_repository.py."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from portal.domain.bible.constants import HighlightColor, MarkCollectionSort, VerseMarkKind, canonical_book_rank
from portal.domain.bible.entities import LatestCollectedVerse, VerseMark, VerseMarkCollectionItem


@dataclass(frozen=True)
class _Version:
    abbreviation: str
    title: str
    localized_title: str
    localized_abbreviation: str | None
    language_tag: str
    is_active: bool


@dataclass(frozen=True)
class _Verse:
    bible_id: str
    book_code: str
    book_title: str
    sequence: float
    chapter: int
    verse: int
    preview: str

    @property
    def passage_id(self) -> str:
        return f"{self.book_code}.{self.chapter}.{self.verse}"


class StubBibleCatalog:
    """Two active versions and a retired one.

    Each has John 3:16, John 3:17, and the merged verse John 3:18-19 addressed as 18.
    1392 also has Genesis 1:1, Psalms 1:1, and Acts 1:1. 111 also has Matthew 1:1 and Acts 1:1.
    Their catalog sequences disagree; scripture order uses the shared book-code canon.
    """

    ACTIVE = ("111", "1392")
    RETIRED = "113"
    VERSES = (16, 17, 18)
    VERSIONS = {
        "111": _Version("WEB", "World English Bible", "World English Bible", "WEB", "en", True),
        "1392": _Version("CCBT", "Chinese Contemporary Bible (Traditional)", "當代譯本", "CCB", "zh-Hant", True),
        "113": _Version("OLD", "Retired", "Retired", None, "en", False),
    }

    def __init__(self) -> None:
        self.version_ids = {bible_id: uuid4() for bible_id in self.VERSIONS}
        self.book_ids: dict[tuple[str, str], UUID] = {}
        self.verses: dict[UUID, _Verse] = {}
        for bible_id, john_sequence in (("111", 60.0), ("1392", 43.0), ("113", 43.0)):
            self._add(bible_id, "JHN", "John", john_sequence, 3, self.VERSES)
        self._add("1392", "GEN", "Genesis", 1.0, 1, (1,))
        self._add("1392", "ACT", "Acts", 44.0, 1, (1,))
        # 111's Matthew (40) and Acts (44) would put 1392's Psalms (42) between them if catalog sequence were the order.
        self._add("111", "MAT", "Matthew", 40.0, 1, (1,))
        self._add("111", "ACT", "Acts", 44.0, 1, (1,))
        self._add("1392", "PSA", "Psalms", 42.0, 1, (1,))

    def _add(self, bible_id: str, book_code: str, book_title: str, sequence: float, chapter: int, verses: tuple[int, ...]) -> None:
        self.book_ids[(bible_id, book_code)] = uuid4()
        for verse in verses:
            self.verses[uuid4()] = _Verse(bible_id, book_code, book_title, sequence, chapter, verse, f"{bible_id} {book_title} {chapter}:{verse}")

    async def find_active_version_id(self, youversion_bible_id: str) -> UUID | None:
        return self.version_ids[youversion_bible_id] if youversion_bible_id in self.ACTIVE else None

    async def find_version_id(self, youversion_bible_id: str) -> UUID | None:
        return self.version_ids.get(youversion_bible_id)

    async def find_book_id(self, bible_version_id: UUID, book_code: str) -> UUID | None:
        bible_id = next((key for key, value in self.version_ids.items() if value == bible_version_id), None)
        return None if bible_id is None else self.book_ids.get((bible_id, book_code))

    async def find_verse_id(self, bible_version_id: UUID, passage_id: str) -> UUID | None:
        for verse_id, verse in self.verses.items():
            if self.version_ids[verse.bible_id] == bible_version_id and verse.passage_id == passage_id:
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
        verse = self._catalog.verses[key[1]]
        row = self.rows[key]
        return VerseMark(
            id=row.id,
            kind=key[2],
            youversion_bible_id=verse.bible_id,
            passage_id=verse.passage_id,
            book_code=verse.book_code,
            chapter=verse.chapter,
            verse=verse.verse,
            color=row.color,
            created_at=row.created_at,
        )

    def _item(self, key: tuple[UUID, UUID, VerseMarkKind]) -> VerseMarkCollectionItem:
        verse = self._catalog.verses[key[1]]
        version = StubBibleCatalog.VERSIONS[verse.bible_id]
        row = self.rows[key]
        return VerseMarkCollectionItem(
            id=row.id,
            kind=key[2],
            youversion_bible_id=verse.bible_id,
            abbreviation=version.abbreviation,
            localized_abbreviation=version.localized_abbreviation,
            title=version.title,
            localized_title=version.localized_title,
            language_tag=version.language_tag,
            is_active=version.is_active,
            passage_id=verse.passage_id,
            book_code=verse.book_code,
            book_title=verse.book_title,
            chapter=verse.chapter,
            verse=verse.verse,
            preview=verse.preview,
            color=row.color,
            created_at=row.created_at,
        )

    def seed_retired(self, *, user_id: UUID, kind: VerseMarkKind, now: datetime) -> None:
        verse_id = next(key for key, verse in self._catalog.verses.items() if (verse.bible_id, verse.passage_id) == (self._catalog.RETIRED, "JHN.3.16"))
        self.rows[(user_id, verse_id, kind)] = _Row(id=uuid4(), color=None, created_at=now)

    async def list_for_chapter(self, *, user_id: UUID, book_id: UUID, chapter: int) -> list[VerseMark]:
        marks = [
            self._mark(key)
            for key, row in self.rows.items()
            if key[0] == user_id
            and row.removed_at is None
            and self._catalog.book_ids[(self._catalog.verses[key[1]].bible_id, self._catalog.verses[key[1]].book_code)] == book_id
            and self._catalog.verses[key[1]].chapter == chapter
        ]
        return sorted(marks, key=lambda mark: (mark.verse, mark.kind))

    async def list_collection(
        self, *, user_id: UUID, kind: VerseMarkKind, version_id: UUID | None, sort: MarkCollectionSort, page: int, page_size: int
    ) -> tuple[list[VerseMarkCollectionItem], int]:
        chosen = []
        for key, row in self.rows.items():
            verse = self._catalog.verses[key[1]]
            if key[0] != user_id or key[2] != kind or row.removed_at is not None:
                continue
            if version_id is not None and self._catalog.version_ids[verse.bible_id] != version_id:
                continue
            chosen.append((verse, self._item(key)))
        if sort == MarkCollectionSort.SCRIPTURE:
            chosen.sort(
                key=lambda pair: (canonical_book_rank(pair[0].book_code), pair[0].book_code, pair[0].chapter, pair[0].verse, pair[0].bible_id, pair[1].id)
            )
        else:
            chosen.sort(key=lambda pair: (pair[1].created_at, pair[1].id), reverse=True)
        items = [item for _verse, item in chosen]
        return items[page * page_size : (page + 1) * page_size], len(items)

    async def count_active(self, *, user_id: UUID) -> tuple[int, int]:
        active = [key[2] for key, row in self.rows.items() if key[0] == user_id and row.removed_at is None]
        return active.count(VerseMarkKind.BOOKMARK), active.count(VerseMarkKind.HIGHLIGHT)

    async def latest_collected(self, *, user_id: UUID) -> LatestCollectedVerse | None:
        newest: dict[UUID, tuple[_Row, UUID]] = {}
        for key, row in self.rows.items():
            if key[0] != user_id or row.removed_at is not None:
                continue
            current = newest.get(key[1])
            if current is None or (row.created_at, row.id) > (current[0].created_at, current[0].id):
                newest[key[1]] = (row, key[1])
        if not newest:
            return None
        verse_id, (row, _) = min(
            newest.items(),
            key=lambda pair: (-pair[1][0].created_at.timestamp(), self._catalog.verses[pair[0]].bible_id, self._catalog.verses[pair[0]].passage_id),
        )
        verse = self._catalog.verses[verse_id]
        version = StubBibleCatalog.VERSIONS[verse.bible_id]
        return LatestCollectedVerse(
            youversion_bible_id=verse.bible_id,
            abbreviation=version.abbreviation,
            localized_abbreviation=version.localized_abbreviation,
            title=version.title,
            localized_title=version.localized_title,
            language_tag=version.language_tag,
            is_active=version.is_active,
            passage_id=verse.passage_id,
            book_code=verse.book_code,
            book_title=verse.book_title,
            chapter=verse.chapter,
            verse=verse.verse,
            preview=verse.preview,
            collected_at=row.created_at,
        )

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
