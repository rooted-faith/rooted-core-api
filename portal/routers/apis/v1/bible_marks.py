"""Private Bookmark and Verse highlight API routes (ROO-258).

Mounted under `/bible`, apart from the anonymous Scripture reads. Every route requires a signed-in End user, is scoped
to the caller's own marks, and forbids caching.
"""

from typing import Annotated
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, Response, status

from portal.application.bible.commands import ChapterMarksQuery, MarkCollectionQuery, RemoveMarkCommand
from portal.application.bible.mappers import (
    chapter_marks_to_api,
    mark_collection_page_to_api,
    mark_collection_summary_to_api,
    mark_removal_to_api,
    save_bookmark_to_command,
    save_highlight_to_command,
    verse_mark_to_api,
)
from portal.application.bible.verse_mark_service import VerseMarkService
from portal.container import Container
from portal.domain.bible.constants import MARK_COLLECTION_PAGE_SIZE_DEFAULT, MARK_COLLECTION_PAGE_SIZE_MAX, MarkCollectionSort, VerseMarkKind
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.bible_marks import (
    ChapterMarksResponse,
    MarkCollectionPageResponse,
    MarkCollectionSummaryResponse,
    MarkRemovalResponse,
    RestoreMarkRequest,
    SaveBookmarkRequest,
    SaveHighlightRequest,
    VerseMarkResponse,
)


def _forbid_caching(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router: AuthRouter = AuthRouter(require_auth=True, optional_auth=False, dependencies=[Depends(_forbid_caching)])

YouVersionBibleId = Annotated[str, Query(min_length=1, max_length=20, description="Public Bible version identifier, e.g. '1392'")]
OptionalYouVersionBibleId = Annotated[
    str | None,
    Query(min_length=1, max_length=20, description="Limit the collection to one Bible version. Omit it to include every version, retired ones included."),
]
PassageId = Annotated[str, Query(min_length=1, max_length=50, description="passageId of the marked verse, e.g. 'JHN.3.16'")]
CollectionSort = Annotated[MarkCollectionSort, Query(description="added: newest original addition first. scripture: book, chapter, verse, then version.")]
CollectionPage = Annotated[int, Query(ge=0, description="Zero-based page")]
CollectionPageSize = Annotated[int, Query(ge=1, le=MARK_COLLECTION_PAGE_SIZE_MAX)]


def _auth_user_id() -> UUID:
    user_context = get_user_context()
    if user_context is None or user_context.user_id is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/marks",
    response_model=ChapterMarksResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_bible_chapter_marks",
    summary="List the caller's bookmarks and highlights in one chapter of one Bible version",
)
@inject
async def list_chapter_marks(
    youversion_bible_id: YouVersionBibleId,
    book_code: Annotated[str, Query(min_length=1, max_length=10, description="Book code, e.g. 'JHN'")],
    chapter: Annotated[int, Query(ge=1, le=200)],
    mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service]),
) -> ChapterMarksResponse:
    query = ChapterMarksQuery(youversion_bible_id=youversion_bible_id, book_code=book_code, chapter=chapter)
    result = await mark_service.list_chapter_marks(auth_user_id=_auth_user_id(), query=query)
    return chapter_marks_to_api(result)


def _collection_query(*, kind: VerseMarkKind, youversion_bible_id: str | None, sort: MarkCollectionSort, page: int, page_size: int) -> MarkCollectionQuery:
    return MarkCollectionQuery(kind=kind, youversion_bible_id=youversion_bible_id, sort=sort, page=page, page_size=page_size)


@router.get(
    "/bookmarks",
    response_model=MarkCollectionPageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_bible_bookmarks",
    summary="List the caller's bookmarks across Bible versions",
)
@inject
async def list_bookmarks(
    youversion_bible_id: OptionalYouVersionBibleId = None,
    sort: CollectionSort = MarkCollectionSort.ADDED,
    page: CollectionPage = 0,
    page_size: CollectionPageSize = MARK_COLLECTION_PAGE_SIZE_DEFAULT,
    mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service]),
) -> MarkCollectionPageResponse:
    query = _collection_query(kind=VerseMarkKind.BOOKMARK, youversion_bible_id=youversion_bible_id, sort=sort, page=page, page_size=page_size)
    return mark_collection_page_to_api(await mark_service.list_collection(auth_user_id=_auth_user_id(), query=query))


@router.get(
    "/highlights",
    response_model=MarkCollectionPageResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="list_bible_highlights",
    summary="List the caller's verse highlights across Bible versions",
)
@inject
async def list_highlights(
    youversion_bible_id: OptionalYouVersionBibleId = None,
    sort: CollectionSort = MarkCollectionSort.ADDED,
    page: CollectionPage = 0,
    page_size: CollectionPageSize = MARK_COLLECTION_PAGE_SIZE_DEFAULT,
    mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service]),
) -> MarkCollectionPageResponse:
    query = _collection_query(kind=VerseMarkKind.HIGHLIGHT, youversion_bible_id=youversion_bible_id, sort=sort, page=page, page_size=page_size)
    return mark_collection_page_to_api(await mark_service.list_collection(auth_user_id=_auth_user_id(), query=query))


@router.get(
    "/marks/summary",
    response_model=MarkCollectionSummaryResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    operation_id="get_bible_mark_summary",
    summary="Count bookmarks and highlights, and return the most recently collected verse",
)
@inject
async def get_mark_summary(mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])) -> MarkCollectionSummaryResponse:
    return mark_collection_summary_to_api(await mark_service.collection_summary(auth_user_id=_auth_user_id()))


@router.put(
    "/bookmarks",
    response_model=VerseMarkResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="save_bible_bookmark",
    summary="Bookmark a verse in one Bible version; repeating it changes nothing",
)
@inject
async def save_bookmark(request: SaveBookmarkRequest, mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])) -> VerseMarkResponse:
    result = await mark_service.save_bookmark(auth_user_id=_auth_user_id(), command=save_bookmark_to_command(request))
    return verse_mark_to_api(result)


@router.delete(
    "/bookmarks",
    response_model=MarkRemovalResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="remove_bible_bookmark",
    summary="Remove a verse's bookmark, keeping its highlight, and get a receipt to undo it",
)
@inject
async def remove_bookmark(
    youversion_bible_id: YouVersionBibleId, passage_id: PassageId, mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])
) -> MarkRemovalResponse:
    command = RemoveMarkCommand(youversion_bible_id=youversion_bible_id, passage_id=passage_id, kind=VerseMarkKind.BOOKMARK)
    return mark_removal_to_api(await mark_service.remove_mark(auth_user_id=_auth_user_id(), command=command))


@router.put(
    "/highlights",
    response_model=VerseMarkResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="save_bible_highlight",
    summary="Highlight a verse in one Bible version, or change its color",
)
@inject
async def save_highlight(request: SaveHighlightRequest, mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])) -> VerseMarkResponse:
    result = await mark_service.save_highlight(auth_user_id=_auth_user_id(), command=save_highlight_to_command(request))
    return verse_mark_to_api(result)


@router.delete(
    "/highlights",
    response_model=MarkRemovalResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="remove_bible_highlight",
    summary="Remove a verse's highlight, keeping its bookmark, and get a receipt to undo it",
)
@inject
async def remove_highlight(
    youversion_bible_id: YouVersionBibleId, passage_id: PassageId, mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])
) -> MarkRemovalResponse:
    command = RemoveMarkCommand(youversion_bible_id=youversion_bible_id, passage_id=passage_id, kind=VerseMarkKind.HIGHLIGHT)
    return mark_removal_to_api(await mark_service.remove_mark(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/marks/restore",
    response_model=VerseMarkResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_200_OK,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="restore_bible_mark",
    summary="Undo one removal, bringing back its original color and added time",
)
@inject
async def restore_mark(request: RestoreMarkRequest, mark_service: VerseMarkService = Depends(Provide[Container.verse_mark_service])) -> VerseMarkResponse:
    return verse_mark_to_api(await mark_service.restore_mark(auth_user_id=_auth_user_id(), receipt_id=request.receipt_id))
