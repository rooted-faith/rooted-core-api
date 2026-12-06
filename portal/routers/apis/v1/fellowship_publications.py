"""Posts, Shares, Announcements, Prayer requests, and Gatherings with explicit audiences, plus prayer, RSVPs, and comments (ADR 0017 / ROO-131, ROO-133, ROO-135).

Mounted under `/fellowships`. Every read and mutation is authorized on the server from the caller's
current membership; a publication the caller may not read answers `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`.
"""

from datetime import date
from typing import Optional
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query, status

from portal.application.fellowship.commands import CommentListQuery, PublicationListQuery
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.fellowship.mappers import (
    add_comment_to_command,
    audience_options_to_api,
    comment_page_to_api,
    comment_to_api,
    edit_publication_to_command,
    gathering_change_preview_to_api,
    occurrence_change_to_command,
    occurrence_list_to_api,
    occurrence_list_to_query,
    prayer_outcome_to_command,
    publication_page_to_api,
    publication_to_api,
    publish_to_command,
    rsvp_to_command,
    rule_change_to_command,
)
from portal.container import Container
from portal.domain.fellowship.constants import OCCURRENCE_PAGE_LIMIT_DEFAULT, FellowshipErrorCode
from portal.exceptions.responses import BadRequestException, UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_publications import (
    AddCommentRequest,
    AudienceOptionsResponse,
    CommentPageResponse,
    CommentResponse,
    EditPublicationRequest,
    GatheringChangePreviewResponse,
    OccurrenceChangeRequest,
    OccurrenceListResponse,
    PublicationPageResponse,
    PublicationResponse,
    PublishRequest,
    RsvpRequest,
    RuleChangeRequest,
    UpdatePrayerOutcomeRequest,
)

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/{fellowship_id}/publications",
    response_model=PublicationPageResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_publications",
    summary="List publications the caller may read: pinned first, then newest",
)
@inject
async def list_publications(
    fellowship_id: UUID,
    kind: Optional[str] = Query(default=None, description="post | share | announcement | prayer | gathering"),
    pinned: Optional[bool] = Query(default=None, description="true: pinned Announcements only; false: unpinned only"),
    gathering_schedule: Optional[str] = Query(default=None, description="regular | one_time: Gatherings of that schedule only"),
    scope: Optional[str] = Query(default=None, description="fellowship | groups"),
    group_id: Optional[UUID] = Query(default=None, description="Audience includes this Group; implies scope=groups"),
    own: Optional[bool] = Query(default=None, description="true: caller's publications under the current membership only"),
    order: Optional[str] = Query(default=None, description="published (default) | next_start (upcoming Gatherings by next start)"),
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=20, ge=1, le=100),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> PublicationPageResponse:
    query = PublicationListQuery(
        fellowship_id=fellowship_id,
        kind=kind,
        pinned=pinned,
        gathering_schedule=gathering_schedule,
        scope=scope,
        group_id=group_id,
        own=own,
        order=order,
        page=page,
        page_size=page_size,
    )
    return publication_page_to_api(await publication_service.list_publications(auth_user_id=_auth_user_id(), query=query))


@router.get(
    "/{fellowship_id}/publications/audience-options",
    response_model=AudienceOptionsResponse,
    response_model_by_alias=True,
    operation_id="get_fellowship_publication_audience_options",
    summary="Audiences the caller may choose for a new publication of this kind",
)
@inject
async def get_audience_options(
    fellowship_id: UUID,
    kind: str = Query(..., description="post | share | announcement | prayer | gathering"),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> AudienceOptionsResponse:
    result = await publication_service.audience_options(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, kind=kind)
    return audience_options_to_api(result)


@router.post(
    "/{fellowship_id}/publications",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="publish_fellowship_publication",
    summary="Publish a Post, Share, Announcement, Prayer request, or Gathering to an explicit audience",
)
@inject
async def publish(
    fellowship_id: UUID, request: PublishRequest, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicationResponse:
    return publication_to_api(await publication_service.publish(auth_user_id=_auth_user_id(), command=publish_to_command(fellowship_id, request)))


@router.get(
    "/{fellowship_id}/publications/{publication_id}",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    operation_id="get_fellowship_publication",
    summary="Get one publication the caller may read",
)
@inject
async def get_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicationResponse:
    result = await publication_service.get_publication(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)
    return publication_to_api(result)


@router.put(
    "/{fellowship_id}/publications/{publication_id}",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="edit_fellowship_publication",
    summary="Edit your own active publication's text and a Gathering's arrangement (the audience never changes)",
)
@inject
async def edit_publication(
    fellowship_id: UUID,
    publication_id: UUID,
    request: EditPublicationRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> PublicationResponse:
    command = edit_publication_to_command(fellowship_id, publication_id, request)
    return publication_to_api(await publication_service.edit(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/withdraw",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="withdraw_fellowship_publication",
    summary="Withdraw your own publication (author only)",
)
@inject
async def withdraw_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> None:
    await publication_service.withdraw(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)


@router.post(
    "/{fellowship_id}/publications/{publication_id}/hide",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="hide_fellowship_publication",
    summary="Hide a publication (Owner/Admin; Group Leader for their own single-Group publications)",
)
@inject
async def hide_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> None:
    await publication_service.hide(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)


@router.put(
    "/{fellowship_id}/publications/{publication_id}/pin",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="pin_fellowship_announcement",
    summary="Pin an Announcement within your announcing scope",
)
@inject
async def pin_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicationResponse:
    result = await publication_service.pin(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)
    return publication_to_api(result)


@router.delete(
    "/{fellowship_id}/publications/{publication_id}/pin",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="unpin_fellowship_announcement",
    summary="Unpin an Announcement within your announcing scope",
)
@inject
async def unpin_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicationResponse:
    result = await publication_service.unpin(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)
    return publication_to_api(result)


@router.put(
    "/{fellowship_id}/publications/{publication_id}/prayer-outcome",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="update_fellowship_prayer_outcome",
    summary="Mark your Prayer request answered or ongoing (author only; withdrawal is separate)",
)
@inject
async def update_prayer_outcome(
    fellowship_id: UUID,
    publication_id: UUID,
    request: UpdatePrayerOutcomeRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> PublicationResponse:
    command = prayer_outcome_to_command(fellowship_id, publication_id, request)
    return publication_to_api(await publication_service.update_prayer_outcome(auth_user_id=_auth_user_id(), command=command))


@router.put(
    "/{fellowship_id}/publications/{publication_id}/prayed",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="pray_for_fellowship_prayer_request",
    summary="Mark that you prayed (代禱); counted once per person, so repeats and retries change nothing",
)
@inject
async def pray(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicationResponse:
    result = await publication_service.pray(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id)
    return publication_to_api(result)


@router.put(
    "/{fellowship_id}/publications/{publication_id}/rsvp",
    response_model=PublicationResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="rsvp_fellowship_gathering",
    summary="Answer a One-time gathering (attending, uncertain, unavailable); replaces your previous answer. Regular gatherings refuse it",
)
@inject
async def rsvp(
    fellowship_id: UUID,
    publication_id: UUID,
    request: RsvpRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> PublicationResponse:
    command = rsvp_to_command(fellowship_id, publication_id, request)
    return publication_to_api(await publication_service.rsvp(auth_user_id=_auth_user_id(), command=command))


def parse_occurrence_after(after: Optional[str]) -> Optional[date]:
    """Parse the exclusive occurrence cursor; refuse non-dates with FELLOWSHIP_INVALID_OCCURRENCE_PAGE."""
    if after is None:
        return None
    try:
        return date.fromisoformat(after)
    except ValueError as exc:
        raise BadRequestException(detail="after must be a calendar date YYYY-MM-DD", error_code=FellowshipErrorCode.INVALID_OCCURRENCE_PAGE.value) from exc


@router.get(
    "/{fellowship_id}/publications/{publication_id}/gathering/occurrences",
    response_model=OccurrenceListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_gathering_occurrences",
    summary="Page a Regular gathering's future occurrences forward (dated rules and exceptions applied; never RSVP)",
)
@inject
async def list_gathering_occurrences(
    fellowship_id: UUID,
    publication_id: UUID,
    after: Optional[str] = Query(default=None, description="Exclusive cursor from the previous page's nextAfter"),
    limit: int = Query(default=OCCURRENCE_PAGE_LIMIT_DEFAULT, description="Page size (1–50)"),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> OccurrenceListResponse:
    query = occurrence_list_to_query(fellowship_id, publication_id, after=parse_occurrence_after(after), limit=limit)
    return occurrence_list_to_api(await publication_service.list_occurrences(auth_user_id=_auth_user_id(), query=query))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/gathering/occurrence-changes/preview",
    response_model=GatheringChangePreviewResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="preview_fellowship_gathering_occurrence_change",
    summary="Preview a single-occurrence change (reschedule, update, cancel, restore) without saving it",
)
@inject
async def preview_occurrence_change(
    fellowship_id: UUID,
    publication_id: UUID,
    request: OccurrenceChangeRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> GatheringChangePreviewResponse:
    command = occurrence_change_to_command(fellowship_id, publication_id, request)
    return gathering_change_preview_to_api(await publication_service.preview_occurrence_change(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/gathering/occurrence-changes",
    response_model=GatheringChangePreviewResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="apply_fellowship_gathering_occurrence_change",
    summary="Apply a single-occurrence change; the response matches its preview",
)
@inject
async def apply_occurrence_change(
    fellowship_id: UUID,
    publication_id: UUID,
    request: OccurrenceChangeRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> GatheringChangePreviewResponse:
    command = occurrence_change_to_command(fellowship_id, publication_id, request)
    return gathering_change_preview_to_api(await publication_service.apply_occurrence_change(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/gathering/rule-changes/preview",
    response_model=GatheringChangePreviewResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="preview_fellowship_gathering_rule_change",
    summary="Preview a dated weekly rule change from an effective date without saving it",
)
@inject
async def preview_rule_change(
    fellowship_id: UUID,
    publication_id: UUID,
    request: RuleChangeRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> GatheringChangePreviewResponse:
    command = rule_change_to_command(fellowship_id, publication_id, request)
    return gathering_change_preview_to_api(await publication_service.preview_rule_change(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/gathering/rule-changes",
    response_model=GatheringChangePreviewResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="apply_fellowship_gathering_rule_change",
    summary="Apply a dated weekly rule change; preserved exceptions are kept and the response matches its preview",
)
@inject
async def apply_rule_change(
    fellowship_id: UUID,
    publication_id: UUID,
    request: RuleChangeRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> GatheringChangePreviewResponse:
    command = rule_change_to_command(fellowship_id, publication_id, request)
    return gathering_change_preview_to_api(await publication_service.apply_rule_change(auth_user_id=_auth_user_id(), command=command))


@router.get(
    "/{fellowship_id}/publications/{publication_id}/comments",
    response_model=CommentPageResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_publication_comments",
    summary="List comments (Encouragements on Prayer requests), oldest first",
)
@inject
async def list_comments(
    fellowship_id: UUID,
    publication_id: UUID,
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=50, ge=1, le=100),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> CommentPageResponse:
    query = CommentListQuery(fellowship_id=fellowship_id, publication_id=publication_id, page=page, page_size=page_size)
    return comment_page_to_api(await publication_service.list_comments(auth_user_id=_auth_user_id(), query=query))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/comments",
    response_model=CommentResponse,
    response_model_by_alias=True,
    status_code=status.HTTP_201_CREATED,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="add_fellowship_publication_comment",
    summary="Comment on, or encourage, a publication you can respond to",
)
@inject
async def add_comment(
    fellowship_id: UUID,
    publication_id: UUID,
    request: AddCommentRequest,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> CommentResponse:
    command = add_comment_to_command(fellowship_id, publication_id, request)
    return comment_to_api(await publication_service.add_comment(auth_user_id=_auth_user_id(), command=command))


@router.post(
    "/{fellowship_id}/publications/{publication_id}/comments/{comment_id}/withdraw",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="withdraw_fellowship_publication_comment",
    summary="Withdraw your own comment (author only)",
)
@inject
async def withdraw_comment(
    fellowship_id: UUID,
    publication_id: UUID,
    comment_id: UUID,
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> None:
    await publication_service.withdraw_comment(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, publication_id=publication_id, comment_id=comment_id)
