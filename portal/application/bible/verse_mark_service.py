"""Private Bookmark and Verse highlight use cases (ROO-258, ROO-259)."""

from collections.abc import Callable
from datetime import datetime, timezone
from math import ceil
from uuid import UUID

from portal.application.bible.commands import ChapterMarksQuery, MarkCollectionQuery, RemoveMarkCommand, SaveBookmarkCommand, SaveHighlightCommand
from portal.application.bible.results import ChapterMarksResult, MarkCollectionPageResult, MarkCollectionSummaryResult, MarkRemovalResult, VerseMarkResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.bible.constants import MARK_RESTORE_WINDOW, MARK_UNDO_WINDOW, BibleErrorCode, HighlightColor, VerseMarkKind
from portal.domain.bible.ports import BibleRepositoryPort, VerseMarkRepositoryPort
from portal.exceptions.responses import ConflictErrorException, NotFoundException, UnauthorizedException
from portal.libs.decorators.sentry_tracer import distributed_trace


class VerseMarkService:
    """Save, read, remove, and restore the caller's own marks, each on one verse of one Bible version."""

    def __init__(
        self,
        mark_repository: VerseMarkRepositoryPort,
        bible_repository: BibleRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._marks = mark_repository
        self._bible = bible_repository
        self._end_user_repository = end_user_repository
        self._now_provider = now_provider

    async def _require_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    async def _require_active_version_id(self, youversion_bible_id: str) -> UUID:
        version_id = await self._bible.find_active_version_id(youversion_bible_id)
        if version_id is None:
            raise NotFoundException(detail=f"Bible version {youversion_bible_id} not found or inactive", error_code=BibleErrorCode.VERSION_NOT_FOUND)
        return version_id

    async def _save(
        self, *, auth_user_id: UUID, youversion_bible_id: str, passage_id: str, kind: VerseMarkKind, color: HighlightColor | None
    ) -> VerseMarkResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        version_id = await self._require_active_version_id(youversion_bible_id)
        verse_id = await self._bible.find_verse_id(version_id, passage_id)
        if verse_id is None:
            raise NotFoundException(detail="Verse not found in this Bible version", error_code=BibleErrorCode.PASSAGE_NOT_FOUND)
        return await self._marks.save(user_id=end_user_id, verse_id=verse_id, kind=kind, color=color, now=self._now_provider())

    @distributed_trace()
    async def list_chapter_marks(self, *, auth_user_id: UUID, query: ChapterMarksQuery) -> ChapterMarksResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        version_id = await self._require_active_version_id(query.youversion_bible_id)
        book_id = await self._bible.find_book_id(version_id, query.book_code)
        if book_id is None:
            raise NotFoundException(detail="Book not found in this Bible version", error_code=BibleErrorCode.PASSAGE_NOT_FOUND)
        marks = await self._marks.list_for_chapter(user_id=end_user_id, book_id=book_id, chapter=query.chapter)
        return ChapterMarksResult(youversion_bible_id=query.youversion_bible_id, book_code=query.book_code, chapter=query.chapter, marks=marks)

    @distributed_trace()
    async def list_collection(self, *, auth_user_id: UUID, query: MarkCollectionQuery) -> MarkCollectionPageResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        version_id = None
        if query.youversion_bible_id is not None:
            version_id = await self._bible.find_version_id(query.youversion_bible_id)
            if version_id is None:
                raise NotFoundException(detail=f"Bible version {query.youversion_bible_id} not found", error_code=BibleErrorCode.VERSION_NOT_FOUND)
        items, total = await self._marks.list_collection(
            user_id=end_user_id, kind=query.kind, version_id=version_id, sort=query.sort, page=query.page, page_size=query.page_size
        )
        total_pages = ceil(total / query.page_size) if total > 0 else 0
        return MarkCollectionPageResult(items=items, page=query.page, page_size=query.page_size, total=total, total_pages=total_pages)

    @distributed_trace()
    async def collection_summary(self, *, auth_user_id: UUID) -> MarkCollectionSummaryResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        bookmark_count, highlight_count = await self._marks.count_active(user_id=end_user_id)
        latest = await self._marks.latest_collected(user_id=end_user_id)
        return MarkCollectionSummaryResult(bookmark_count=bookmark_count, highlight_count=highlight_count, latest=latest)

    @distributed_trace()
    async def save_bookmark(self, *, auth_user_id: UUID, command: SaveBookmarkCommand) -> VerseMarkResult:
        return await self._save(
            auth_user_id=auth_user_id, youversion_bible_id=command.youversion_bible_id, passage_id=command.passage_id, kind=VerseMarkKind.BOOKMARK, color=None
        )

    @distributed_trace()
    async def save_highlight(self, *, auth_user_id: UUID, command: SaveHighlightCommand) -> VerseMarkResult:
        return await self._save(
            auth_user_id=auth_user_id,
            youversion_bible_id=command.youversion_bible_id,
            passage_id=command.passage_id,
            kind=VerseMarkKind.HIGHLIGHT,
            color=command.color,
        )

    @distributed_trace()
    async def remove_mark(self, *, auth_user_id: UUID, command: RemoveMarkCommand) -> MarkRemovalResult:
        """Remove one kind of mark. The version need not be active: a retired version must not trap marks."""
        end_user_id = await self._require_end_user_id(auth_user_id)
        receipt_id = await self._marks.remove(
            user_id=end_user_id, youversion_bible_id=command.youversion_bible_id, passage_id=command.passage_id, kind=command.kind, now=self._now_provider()
        )
        if receipt_id is None:
            raise NotFoundException(detail=f"No {command.kind.value} on this verse", error_code=BibleErrorCode.MARK_NOT_FOUND)
        return MarkRemovalResult(receipt_id=receipt_id, undo_window_seconds=int(MARK_UNDO_WINDOW.total_seconds()))

    @distributed_trace()
    async def restore_mark(self, *, auth_user_id: UUID, receipt_id: UUID) -> VerseMarkResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        now = self._now_provider()
        restored = await self._marks.restore(user_id=end_user_id, receipt_id=receipt_id, removed_since=now - MARK_RESTORE_WINDOW, now=now)
        if restored is not None:
            return restored
        if await self._marks.get_active_by_receipt(user_id=end_user_id, receipt_id=receipt_id) is not None:
            raise ConflictErrorException(detail="This mark was already restored", error_code=BibleErrorCode.MARK_ALREADY_RESTORED)
        raise NotFoundException(detail="This removal can no longer be undone", error_code=BibleErrorCode.MARK_RECEIPT_NOT_FOUND)
