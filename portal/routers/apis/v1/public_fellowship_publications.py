"""Anonymous reduced reads of public Fellowship publications (ADR 0017 / ROO-139).

Mounted under `/public/fellowships`. No sign-in is needed and none is used: these routes are read-only,
return a reduced copy without comments, prayer, attendance, audience, online join links, or End user ids, and grant no
interaction. Commenting, prayer, RSVPs, and every change stay on the member routes, which require a
current membership. Fellowship discoverability never grants or revokes a publication's public reading.
"""

from typing import Optional
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, Query

from portal.application.fellowship.commands import PublicPublicationListQuery
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.fellowship.mappers import occurrence_list_to_api, occurrence_list_to_query, public_publication_page_to_api, public_publication_to_api
from portal.container import Container
from portal.domain.fellowship.constants import OCCURRENCE_PAGE_LIMIT_DEFAULT
from portal.libs.depends.rate_limiters import READ_RATE_LIMITERS
from portal.routers.apis.v1.fellowship_publications import parse_occurrence_after
from portal.serializers.apis.v1.fellowship_publications import OccurrenceListResponse, PublicPublicationPageResponse, PublicPublicationResponse

router = APIRouter()


@router.get(
    "/{fellowship_id}/publications",
    response_model=PublicPublicationPageResponse,
    response_model_by_alias=True,
    dependencies=[*READ_RATE_LIMITERS],
    operation_id="list_public_fellowship_publications",
    summary="List a Fellowship's public publications (reduced, no sign-in): pinned first, then newest",
)
@inject
async def list_public_publications(
    fellowship_id: UUID,
    kind: Optional[str] = Query(default=None, description="post | announcement | gathering"),
    gathering_schedule: Optional[str] = Query(default=None, description="regular | one_time: Gatherings of that schedule only"),
    page: int = Query(default=0, ge=0),
    page_size: int = Query(default=20, ge=1, le=100),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> PublicPublicationPageResponse:
    query = PublicPublicationListQuery(fellowship_id=fellowship_id, kind=kind, gathering_schedule=gathering_schedule, page=page, page_size=page_size)
    return public_publication_page_to_api(await publication_service.list_public_publications(query=query))


@router.get(
    "/{fellowship_id}/publications/{publication_id}",
    response_model=PublicPublicationResponse,
    response_model_by_alias=True,
    dependencies=[*READ_RATE_LIMITERS],
    operation_id="get_public_fellowship_publication",
    summary="Get one public publication (reduced, no sign-in)",
)
@inject
async def get_public_publication(
    fellowship_id: UUID, publication_id: UUID, publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service])
) -> PublicPublicationResponse:
    result = await publication_service.get_public_publication(fellowship_id=fellowship_id, publication_id=publication_id)
    return public_publication_to_api(result)


@router.get(
    "/{fellowship_id}/publications/{publication_id}/gathering/occurrences",
    response_model=OccurrenceListResponse,
    response_model_by_alias=True,
    dependencies=[*READ_RATE_LIMITERS],
    operation_id="list_public_fellowship_gathering_occurrences",
    summary="Page a public Regular gathering's future occurrences forward (no sign-in, no join link, never RSVP)",
)
@inject
async def list_public_gathering_occurrences(
    fellowship_id: UUID,
    publication_id: UUID,
    after: Optional[str] = Query(default=None, description="Exclusive cursor from the previous page's nextAfter"),
    limit: int = Query(default=OCCURRENCE_PAGE_LIMIT_DEFAULT, description="Page size (1–50)"),
    publication_service: FellowshipPublicationService = Depends(Provide[Container.fellowship_publication_service]),
) -> OccurrenceListResponse:
    query = occurrence_list_to_query(fellowship_id, publication_id, after=parse_occurrence_after(after), limit=limit)
    return occurrence_list_to_api(await publication_service.list_public_occurrences(query=query))
