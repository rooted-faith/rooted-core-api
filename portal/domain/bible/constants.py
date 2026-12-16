from datetime import timedelta
from enum import StrEnum

# On each bible.verses.lines entry: does it continue the previous line's publisher block? Absent on lines filled before ROO-67.
CONTINUES_KEY = "continues"

MARK_UNDO_WINDOW = timedelta(seconds=10)
# The Undo window plus network time: the App's clients allow 10 s to connect and 10 s to receive, on the removal and again on the restore.
MARK_RESTORE_WINDOW = timedelta(seconds=60)


class BibleErrorCode(StrEnum):
    VERSION_NOT_FOUND = "VERSION_NOT_FOUND"
    PASSAGE_NOT_FOUND = "PASSAGE_NOT_FOUND"
    MARK_NOT_FOUND = "MARK_NOT_FOUND"
    MARK_RECEIPT_NOT_FOUND = "MARK_RECEIPT_NOT_FOUND"
    MARK_ALREADY_RESTORED = "MARK_ALREADY_RESTORED"


class VerseMarkKind(StrEnum):
    BOOKMARK = "bookmark"
    HIGHLIGHT = "highlight"


class HighlightColor(StrEnum):
    """Stable tokens; each client picks the shade."""

    YELLOW = "yellow"
    GREEN = "green"
    BLUE = "blue"
    PURPLE = "purple"


class MarkCollectionSort(StrEnum):
    """How a Bookmark or Verse highlight collection is ordered."""

    ADDED = "added"
    SCRIPTURE = "scripture"


# Protestant book order. bible.books.sequence is an import timestamp plus a per-edition offset, so it is not comparable across versions.
CANONICAL_BOOK_CODES: tuple[str, ...] = (
    "GEN",
    "EXO",
    "LEV",
    "NUM",
    "DEU",
    "JOS",
    "JDG",
    "RUT",
    "1SA",
    "2SA",
    "1KI",
    "2KI",
    "1CH",
    "2CH",
    "EZR",
    "NEH",
    "EST",
    "JOB",
    "PSA",
    "PRO",
    "ECC",
    "SNG",
    "ISA",
    "JER",
    "LAM",
    "EZK",
    "DAN",
    "HOS",
    "JOL",
    "AMO",
    "OBA",
    "JON",
    "MIC",
    "NAM",
    "HAB",
    "ZEP",
    "HAG",
    "ZEC",
    "MAL",
    "MAT",
    "MRK",
    "LUK",
    "JHN",
    "ACT",
    "ROM",
    "1CO",
    "2CO",
    "GAL",
    "EPH",
    "PHP",
    "COL",
    "1TH",
    "2TH",
    "1TI",
    "2TI",
    "TIT",
    "PHM",
    "HEB",
    "JAS",
    "1PE",
    "2PE",
    "1JN",
    "2JN",
    "3JN",
    "JUD",
    "REV",
)
CANONICAL_BOOK_RANK = {code: rank for rank, code in enumerate(CANONICAL_BOOK_CODES)}


def canonical_book_rank(book_code: str) -> int:
    """Shared book order. A code outside the list sorts after it, then by the code itself."""

    return CANONICAL_BOOK_RANK.get(book_code, len(CANONICAL_BOOK_CODES))


MARK_COLLECTION_PAGE_SIZE_DEFAULT = 20
MARK_COLLECTION_PAGE_SIZE_MAX = 100
