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
