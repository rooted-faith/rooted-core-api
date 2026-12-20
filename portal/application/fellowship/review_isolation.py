"""Keep store reviewers and their private Fellowships paired, even while sign-in is disabled."""

from uuid import UUID

from portal.config import settings
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.auth.constants import REVIEW_STORES
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ForbiddenException


def require_review_boundary(auth_user_id: UUID, fellowship_id: UUID | None = None) -> None:
    for store in REVIEW_STORES.values():
        reviewer, sandbox, _ = settings.review_identity(store)
        if (str(auth_user_id) == reviewer) != (str(fellowship_id) == sandbox):
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)


async def check_applicant(members: EndUserRepositoryPort, user_id: UUID, fellowship_id: UUID) -> None:
    if any(pin.auth_id or pin.fellowship_id for pin in (settings.review_identity(store) for store in REVIEW_STORES.values())):
        member = await members.get_by_id(user_id)
        if not member:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        require_review_boundary(member.auth_user_id, fellowship_id)
