"""Bible marks on real PostgreSQL (ROO-258): uniqueness, ownership, timestamps, and restore races.

Each simulated request runs the real service and repositories on its own Session and commits afterwards, as
CoreRequestMiddleware does for both successful and handled-error responses.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from asyncpg import CheckViolationError, RestrictViolationError, UniqueViolationError

from portal.application.bible.commands import ChapterMarksQuery, RemoveMarkCommand, SaveBookmarkCommand, SaveHighlightCommand
from portal.application.bible.verse_mark_service import VerseMarkService
from portal.domain.app.entities import EndUser
from portal.domain.bible.constants import BibleErrorCode, HighlightColor, VerseMarkKind
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
from portal.infrastructure.persistence.repositories.bible.verse_mark_repository import VerseMarkRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import open_session_or_skip
from tests.infrastructure.persistence.repositories.fellowship.test_fellowship_admission_concurrency import Committed, EndUsers

START = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
BOOKMARK, HIGHLIGHT = VerseMarkKind.BOOKMARK, VerseMarkKind.HIGHLIGHT


class Marks(Committed):
    """Committed End users and a small catalog: two versions, each with John 3:16, 3:17, and 4:1."""

    def __init__(self, session: Session):
        super().__init__(session)
        self.versions: list[str] = []
        self.now = START

    async def version(self) -> str:
        bible_id = f"t{uuid4().hex[:12]}"
        version_id = await self.session.fetchval(
            "INSERT INTO bible.versions (youversion_bible_id, abbreviation, title, localized_title, language_tag, is_active)"
            " VALUES ($1, 'TST', 'Test', 'Test', 'en', true) RETURNING id",
            bible_id,
        )
        self.versions.append(bible_id)
        book_id = await self.session.fetchval(
            "INSERT INTO bible.books (bible_version_id, book_code, title, canon, chapter_count) VALUES ($1, 'JHN', 'John', 'new_testament', 21) RETURNING id",
            version_id,
        )
        for chapter, verse in ((3, 16), (3, 17), (4, 1)):
            await self.session.fetchval(
                "INSERT INTO bible.verses (book_id, chapter, verse, passage_id) VALUES ($1, $2, $3, $4) RETURNING id",
                book_id,
                chapter,
                verse,
                f"JHN.{chapter}.{verse}",
            )
        return bible_id

    def service(self, session: Session) -> VerseMarkService:
        return VerseMarkService(
            mark_repository=VerseMarkRepository(session),
            bible_repository=BibleRepository(session),
            end_user_repository=EndUsers(self.end_users),
            now_provider=lambda: self.now,
        )

    async def request(self, call):
        """Run one request on its own connection; return the result or the API error code."""
        session = await open_session_or_skip()
        try:
            try:
                outcome = await call(self.service(session))
            except ApiBaseException as error:
                outcome = error.error_code
            await session.commit()
            return outcome
        finally:
            await session.close()

    async def race(self, first, second):
        """Run `first`, start `second` while `first` is uncommitted, and commit `first` only once `second` waits for its lock."""
        session = await open_session_or_skip()
        try:
            holder_pid = await session.fetchval("SELECT pg_backend_pid()")
            first_outcome = await first(self.service(session))
            waiting = asyncio.create_task(self.request(second))
            async with asyncio.timeout(5):
                while not await self.session.fetchval("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE $1 = ANY (pg_blocking_pids(pid)))", holder_pid):
                    assert not waiting.done(), f"second request did not wait: {waiting.result()}"
                    await asyncio.sleep(0.02)
            await session.commit()
            return first_outcome, await waiting
        finally:
            await session.close()

    async def rows(self, owner: EndUser) -> int:
        return await self.session.fetchval("SELECT count(*) FROM bible.verse_marks WHERE user_id = $1", owner.id)

    async def cleanup(self) -> None:
        await super().cleanup()
        for bible_id in self.versions:
            await self.session.fetchval("DELETE FROM bible.versions WHERE youversion_bible_id = $1 RETURNING id", bible_id)


@pytest_asyncio.fixture
async def marks():
    session = await open_session_or_skip()
    if await session.fetchval("SELECT to_regclass('bible.verse_marks') IS NULL"):
        await session.close()
        pytest.skip("bible.verse_marks is not migrated yet (docs/migrations/roo-258-verse-marks-checklist.md)")
    rows = Marks(session)
    try:
        yield rows
    finally:
        await rows.cleanup()
        await session.close()


def bookmark(owner: EndUser, bible_id: str, passage_id: str = "JHN.3.16"):
    return lambda service: service.save_bookmark(
        auth_user_id=owner.auth_user_id, command=SaveBookmarkCommand(youversion_bible_id=bible_id, passage_id=passage_id)
    )


def highlight(owner: EndUser, bible_id: str, color: HighlightColor = HighlightColor.YELLOW, passage_id: str = "JHN.3.16"):
    return lambda service: service.save_highlight(
        auth_user_id=owner.auth_user_id, command=SaveHighlightCommand(youversion_bible_id=bible_id, passage_id=passage_id, color=color)
    )


def remove(owner: EndUser, bible_id: str, kind: VerseMarkKind):
    return lambda service: service.remove_mark(
        auth_user_id=owner.auth_user_id, command=RemoveMarkCommand(youversion_bible_id=bible_id, passage_id="JHN.3.16", kind=kind)
    )


def restore(owner: EndUser, receipt_id: UUID):
    return lambda service: service.restore_mark(auth_user_id=owner.auth_user_id, receipt_id=receipt_id)


async def chapter(marks: Marks, owner: EndUser, bible_id: str, number: int = 3):
    query = ChapterMarksQuery(youversion_bible_id=bible_id, book_code="JHN", chapter=number)
    return (await marks.request(lambda service: service.list_chapter_marks(auth_user_id=owner.auth_user_id, query=query))).marks


@pytest.mark.asyncio
async def test_chapter_read_returns_only_the_owners_active_marks_of_that_version_and_chapter(marks) -> None:
    alice, bob = await marks.end_user(), await marks.end_user()
    first, second = await marks.version(), await marks.version()
    later_verse = await marks.request(bookmark(alice, first, "JHN.3.17"))
    saved_highlight = await marks.request(highlight(alice, first))
    saved_bookmark = await marks.request(bookmark(alice, first))
    other_chapter = await marks.request(bookmark(alice, first, "JHN.4.1"))
    other_version = await marks.request(highlight(alice, second, HighlightColor.BLUE))
    bobs = await marks.request(highlight(bob, first, HighlightColor.PURPLE))

    assert await chapter(marks, alice, first) == [saved_bookmark, saved_highlight, later_verse]
    assert await chapter(marks, alice, first, 4) == [other_chapter]
    assert await chapter(marks, alice, second) == [other_version]
    assert await chapter(marks, bob, first) == [bobs]
    assert (saved_highlight.youversion_bible_id, saved_highlight.passage_id, saved_highlight.created_at) == (first, "JHN.3.16", START)


@pytest.mark.asyncio
async def test_repeats_and_recoloring_keep_one_row_and_the_added_time(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    original = await marks.request(highlight(owner, bible_id))
    saved_bookmark = await marks.request(bookmark(owner, bible_id))
    marks.now += timedelta(hours=1)

    assert await marks.request(highlight(owner, bible_id)) == original
    assert await marks.request(bookmark(owner, bible_id)) == saved_bookmark
    assert await marks.request(highlight(owner, bible_id, HighlightColor.GREEN)) == original.model_copy(update={"color": HighlightColor.GREEN})
    assert await marks.rows(owner) == 2


@pytest.mark.asyncio
async def test_remove_and_restore_bring_back_the_exact_mark_and_leave_the_other_kind(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    saved_bookmark = await marks.request(bookmark(owner, bible_id))
    original = await marks.request(highlight(owner, bible_id, HighlightColor.PURPLE))
    marks.now += timedelta(hours=1)

    receipt = await marks.request(remove(owner, bible_id, HIGHLIGHT))
    assert await chapter(marks, owner, bible_id) == [saved_bookmark]
    assert await marks.request(remove(owner, bible_id, HIGHLIGHT)) == BibleErrorCode.MARK_NOT_FOUND

    assert await marks.request(restore(owner, receipt.receipt_id)) == original
    assert await chapter(marks, owner, bible_id) == [saved_bookmark, original]
    assert await marks.request(restore(owner, receipt.receipt_id)) == BibleErrorCode.MARK_ALREADY_RESTORED


@pytest.mark.asyncio
async def test_another_account_can_neither_remove_nor_restore_a_mark(marks) -> None:
    alice, bob, bible_id = await marks.end_user(), await marks.end_user(), await marks.version()
    original = await marks.request(bookmark(alice, bible_id))

    assert await marks.request(remove(bob, bible_id, BOOKMARK)) == BibleErrorCode.MARK_NOT_FOUND
    receipt = await marks.request(remove(alice, bible_id, BOOKMARK))
    assert await marks.request(restore(bob, receipt.receipt_id)) == BibleErrorCode.MARK_RECEIPT_NOT_FOUND
    assert await marks.request(restore(alice, receipt.receipt_id)) == original
    assert await marks.request(restore(bob, receipt.receipt_id)) == BibleErrorCode.MARK_RECEIPT_NOT_FOUND


@pytest.mark.asyncio
async def test_a_receipt_expires_and_is_voided_by_adding_the_mark_again(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    await marks.request(highlight(owner, bible_id))
    expired = await marks.request(remove(owner, bible_id, HIGHLIGHT))
    marks.now += timedelta(seconds=61)
    assert await marks.request(restore(owner, expired.receipt_id)) == BibleErrorCode.MARK_RECEIPT_NOT_FOUND

    again = await marks.request(highlight(owner, bible_id, HighlightColor.BLUE))
    assert again.created_at == marks.now
    voided = await marks.request(remove(owner, bible_id, HIGHLIGHT))
    await marks.request(highlight(owner, bible_id, HighlightColor.GREEN))
    assert await marks.request(restore(owner, voided.receipt_id)) == BibleErrorCode.MARK_RECEIPT_NOT_FOUND
    assert [mark.color for mark in await chapter(marks, owner, bible_id)] == [HighlightColor.GREEN]
    assert await marks.rows(owner) == 1


@pytest.mark.asyncio
async def test_two_first_saves_racing_leave_one_mark(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()

    first, second = await marks.race(highlight(owner, bible_id), highlight(owner, bible_id, HighlightColor.BLUE))

    assert (second.id, second.created_at, second.color) == (first.id, first.created_at, HighlightColor.BLUE)
    assert await marks.rows(owner) == 1


@pytest.mark.asyncio
async def test_two_restores_racing_succeed_once(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    original = await marks.request(bookmark(owner, bible_id))
    receipt = await marks.request(remove(owner, bible_id, BOOKMARK))

    outcomes = await marks.race(restore(owner, receipt.receipt_id), restore(owner, receipt.receipt_id))

    assert outcomes == (original, BibleErrorCode.MARK_ALREADY_RESTORED)
    assert await chapter(marks, owner, bible_id) == [original]


@pytest.mark.asyncio
async def test_a_restore_racing_a_new_save_cannot_overwrite_it(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    await marks.request(highlight(owner, bible_id))
    receipt = await marks.request(remove(owner, bible_id, HIGHLIGHT))

    saved, outcome = await marks.race(highlight(owner, bible_id, HighlightColor.BLUE), restore(owner, receipt.receipt_id))

    assert outcome == BibleErrorCode.MARK_RECEIPT_NOT_FOUND
    assert await chapter(marks, owner, bible_id) == [saved]


@pytest.mark.asyncio
async def test_two_removals_racing_issue_one_receipt(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    original = await marks.request(bookmark(owner, bible_id))

    receipt, outcome = await marks.race(remove(owner, bible_id, BOOKMARK), remove(owner, bible_id, BOOKMARK))

    assert outcome == BibleErrorCode.MARK_NOT_FOUND
    assert await marks.request(restore(owner, receipt.receipt_id)) == original


@pytest.mark.asyncio
async def test_the_schema_itself_refuses_duplicates_bad_colors_and_catalog_deletion(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    await marks.request(highlight(owner, bible_id))
    verse_id = await marks.session.fetchval("SELECT verse_id FROM bible.verse_marks WHERE user_id = $1", owner.id)
    insert = "INSERT INTO bible.verse_marks (user_id, verse_id, kind, color) VALUES ($1, $2, $3, $4) RETURNING id"

    with pytest.raises(UniqueViolationError):
        await marks.session.fetchval(insert, owner.id, verse_id, "highlight", "blue")
    for kind, color in (("bookmark", "blue"), ("highlight", None)):
        with pytest.raises(CheckViolationError):
            await marks.session.fetchval(insert, uuid4(), verse_id, kind, color)
    with pytest.raises(RestrictViolationError):
        await marks.session.fetchval("DELETE FROM bible.versions WHERE youversion_bible_id = $1 RETURNING id", bible_id)


@pytest.mark.asyncio
async def test_deleting_the_end_user_deletes_active_and_removed_marks(marks) -> None:
    owner, bible_id = await marks.end_user(), await marks.version()
    await marks.request(highlight(owner, bible_id))
    await marks.request(bookmark(owner, bible_id))
    await marks.request(remove(owner, bible_id, BOOKMARK))
    assert await marks.rows(owner) == 2

    await marks.session.fetchval("DELETE FROM app.\"user\" WHERE id = $1 RETURNING id", owner.id)

    assert await marks.rows(owner) == 0
