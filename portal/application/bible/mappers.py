"""
Map bible application results to API serializers.
"""

from portal.application.bible.commands import SaveBookmarkCommand, SaveHighlightCommand
from portal.application.bible.results import (
    BibleBookListResult,
    BibleChapterResult,
    BiblePassageResult,
    BibleSearchPageResult,
    BibleVersionListResult,
    ChapterMarksResult,
    MarkRemovalResult,
    VerseMarkResult,
)
from portal.serializers.admin.v1.bible import (
    AdminBibleBook,
    AdminBibleBookList,
    AdminBibleChapterDetail,
    AdminBibleVerse,
    AdminBibleVersion,
    AdminBibleVersionList,
)
from portal.serializers.apis.v1.bible import (
    BibleBook,
    BibleBookList,
    BibleChapterDetail,
    BiblePassageDetail,
    BibleSearchResponse,
    BibleSearchResult,
    BibleVerse,
    BibleVersion,
    BibleVersionList,
)
from portal.serializers.apis.v1.bible_marks import ChapterMarksResponse, MarkRemovalResponse, SaveBookmarkRequest, SaveHighlightRequest, VerseMarkResponse


def bible_version_list_to_api(result: BibleVersionListResult) -> BibleVersionList:
    return BibleVersionList(versions=[BibleVersion.model_validate(item.model_dump()) for item in result.versions])


def bible_book_list_to_api(result: BibleBookListResult) -> BibleBookList:
    return BibleBookList(
        old_testament=[BibleBook.model_validate(item.model_dump()) for item in result.old_testament],
        new_testament=[BibleBook.model_validate(item.model_dump()) for item in result.new_testament],
    )


def bible_chapter_to_api(result: BibleChapterResult) -> BibleChapterDetail:
    return BibleChapterDetail(
        bible_version_id=result.bible_version_id,
        youversion_bible_id=result.youversion_bible_id,
        bible_title=result.bible_title,
        book_id=result.book_id,
        book_code=result.book_code,
        book_name=result.book_name,
        chapter=result.chapter,
        verses=[BibleVerse(passage_id=item.passage_id, verse=item.verse, verse_end=item.verse_end, lines=item.lines) for item in result.verses],
    )


def bible_passage_to_api(result: BiblePassageResult) -> BiblePassageDetail:
    return BiblePassageDetail(
        start=result.start,
        end=result.end,
        ref=result.ref,
        verses=[BibleVerse(passage_id=item.passage_id, verse=item.verse, verse_end=item.verse_end, lines=item.lines) for item in result.verses],
    )


def bible_search_page_to_api(result: BibleSearchPageResult) -> BibleSearchResponse:
    return BibleSearchResponse(
        results=[BibleSearchResult.model_validate(item.model_dump()) for item in result.results], total=result.total, limit=result.limit, offset=result.offset
    )


def bible_version_list_to_admin_api(result: BibleVersionListResult) -> AdminBibleVersionList:
    return AdminBibleVersionList(versions=[AdminBibleVersion.model_validate(item.model_dump()) for item in result.versions])


def bible_book_list_to_admin_api(result: BibleBookListResult) -> AdminBibleBookList:
    return AdminBibleBookList(
        old_testament=[AdminBibleBook.model_validate(item.model_dump()) for item in result.old_testament],
        new_testament=[AdminBibleBook.model_validate(item.model_dump()) for item in result.new_testament],
    )


def bible_chapter_to_admin_api(result: BibleChapterResult) -> AdminBibleChapterDetail:
    return AdminBibleChapterDetail(
        bible_version_id=result.bible_version_id,
        youversion_bible_id=result.youversion_bible_id,
        bible_title=result.bible_title,
        book_id=result.book_id,
        book_code=result.book_code,
        book_name=result.book_name,
        chapter=result.chapter,
        verses=[AdminBibleVerse.model_validate(item.model_dump()) for item in result.verses],
    )


def save_bookmark_to_command(request: SaveBookmarkRequest) -> SaveBookmarkCommand:
    return SaveBookmarkCommand(youversion_bible_id=request.youversion_bible_id, passage_id=request.passage_id)


def save_highlight_to_command(request: SaveHighlightRequest) -> SaveHighlightCommand:
    return SaveHighlightCommand(youversion_bible_id=request.youversion_bible_id, passage_id=request.passage_id, color=request.color)


def verse_mark_to_api(result: VerseMarkResult) -> VerseMarkResponse:
    return VerseMarkResponse.model_validate(result.model_dump())


def chapter_marks_to_api(result: ChapterMarksResult) -> ChapterMarksResponse:
    return ChapterMarksResponse(
        youversion_bible_id=result.youversion_bible_id,
        book_code=result.book_code,
        chapter=result.chapter,
        marks=[verse_mark_to_api(mark) for mark in result.marks],
    )


def mark_removal_to_api(result: MarkRemovalResult) -> MarkRemovalResponse:
    return MarkRemovalResponse(receipt_id=result.receipt_id, undo_window_seconds=result.undo_window_seconds)
