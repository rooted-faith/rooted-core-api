"""SQL for End-user account deletion (ROO-148).

The schema already encodes what happens to the rest: rows owned by the End user cascade with
`app.user` (memberships and through them care, RSVPs, and notification preferences; comments,
prayer actions, applications, Encounter data, Devices), while community records keep their row and
null the pointer (Announcement/Gathering authorship, invitations issued, decisions made, reports filed).
"""

from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import aliased

from portal.domain.app.entities import ContributionCounts, GroupAwaitingLeader, OwnedFellowship
from portal.domain.fellowship.constants import GROUP_LEADING_ROLES, CommentStatus, FellowshipRole, PublicationKind, PublicationStatus
from portal.libs.database import Session
from portal.models.app import AppUser
from portal.models.auth import AuthRefreshToken, AuthUser, AuthUserRole
from portal.models.fellowship import FellowshipFellowship, FellowshipGroup, FellowshipMembership, FellowshipPublication, FellowshipPublicationComment

_PERSONAL_KINDS = (PublicationKind.POST.value, PublicationKind.SHARE.value, PublicationKind.PRAYER.value)
_LEADING_ROLES = [role.value for role in GROUP_LEADING_ROLES]
_COUNT_FIELDS = {
    PublicationKind.POST.value: "posts",
    PublicationKind.SHARE.value: "shares",
    PublicationKind.PRAYER.value: "prayer_requests",
    PublicationKind.ANNOUNCEMENT.value: "announcements",
    PublicationKind.GATHERING.value: "gatherings",
}


class AccountDeletionRepository:
    """Read deletion prerequisites and delete one End user's rows."""

    def __init__(self, session: Session):
        self._session = session

    def _member_fellowships(self, end_user_id: UUID):
        return (
            self._session.select(FellowshipFellowship.id, FellowshipFellowship.name)
            .select_from(FellowshipMembership)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipMembership.fellowship_id)
            .where(FellowshipMembership.user_id == end_user_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipFellowship.is_deleted == False)
        )

    async def list_fellowship_ids(self, end_user_id: UUID) -> list[UUID]:
        return await self._member_fellowships(end_user_id).fetchvals() or []

    async def lock_end_user(self, end_user_id: UUID) -> None:
        # FOR UPDATE conflicts with the KEY SHARE lock a foreign-key insert takes; execute() keeps it until commit.
        await self._session.execute(sa.select(AppUser.id).where(AppUser.id == end_user_id).with_for_update())

    async def list_owned_fellowships(self, end_user_id: UUID) -> list[OwnedFellowship]:
        rows = await (
            self._member_fellowships(end_user_id)
            .where(FellowshipMembership.role == FellowshipRole.OWNER.value)
            .order_by([FellowshipFellowship.name, FellowshipFellowship.id])
            .fetch(as_model=OwnedFellowship)
        )
        return rows or []

    async def list_groups_awaiting_leader(self, end_user_id: UUID) -> list[GroupAwaitingLeader]:
        other = aliased(FellowshipMembership)
        another_leader = (
            sa.select(other.id)
            .where(other.group_id == FellowshipMembership.group_id)
            .where(other.id != FellowshipMembership.id)
            .where(other.is_deleted == False)
            .where(other.role.in_(_LEADING_ROLES))
            .exists()
        )
        rows = await (
            self._session.select(
                FellowshipFellowship.id.label("fellowship_id"),
                FellowshipFellowship.name.label("fellowship_name"),
                FellowshipGroup.id.label("group_id"),
                FellowshipGroup.name.label("group_name"),
            )
            .select_from(FellowshipMembership)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipMembership.fellowship_id)
            .join(FellowshipGroup, FellowshipGroup.id == FellowshipMembership.group_id)
            .where(FellowshipMembership.user_id == end_user_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipMembership.role.in_(_LEADING_ROLES))
            .where(FellowshipFellowship.is_deleted == False)
            .where(FellowshipGroup.is_deleted == False)
            .where(FellowshipGroup.archived_at.is_(None))
            .where(~another_leader)
            .order_by([FellowshipFellowship.name, FellowshipGroup.name, FellowshipGroup.id])
            .fetch(as_model=GroupAwaitingLeader)
        )
        return rows or []

    async def count_contributions(self, end_user_id: UUID) -> ContributionCounts:
        """Count what other people can still read: not withdrawn, in a Fellowship that was not dissolved."""
        by_kind = await (
            self._session.select(FellowshipPublication.kind, sa.func.count().label("total"))
            .select_from(FellowshipPublication)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipPublication.fellowship_id)
            .where(FellowshipPublication.author_user_id == end_user_id)
            .where(FellowshipPublication.is_deleted == False)
            .where(FellowshipPublication.status != PublicationStatus.WITHDRAWN.value)
            .where(FellowshipFellowship.is_deleted == False)
            .group_by(FellowshipPublication.kind)
            .fetchdict("kind", "total")
        )
        comments = await (
            self._session.select(sa.func.count())
            .select_from(FellowshipPublicationComment)
            .join(FellowshipPublication, FellowshipPublication.id == FellowshipPublicationComment.publication_id)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipPublicationComment.fellowship_id)
            .where(FellowshipPublicationComment.author_user_id == end_user_id)
            .where(FellowshipPublicationComment.status == CommentStatus.ACTIVE.value)
            .where(FellowshipPublication.is_deleted == False)
            .where(FellowshipPublication.status != PublicationStatus.WITHDRAWN.value)
            .where(FellowshipFellowship.is_deleted == False)
            .fetchval()
        )
        counts = {_COUNT_FIELDS[kind]: int(total) for kind, total in (by_kind or {}).items() if kind in _COUNT_FIELDS}
        return ContributionCounts(comments=int(comments or 0), **counts)

    async def delete_personal_publications(self, end_user_id: UUID) -> None:
        # Every status and every Fellowship, dissolved ones included; comments, prayers, and reports on them cascade.
        await (
            self._session.delete(FellowshipPublication)
            .where(FellowshipPublication.author_user_id == end_user_id)
            .where(FellowshipPublication.kind.in_(_PERSONAL_KINDS))
            .execute()
        )

    async def delete_end_user(self, end_user_id: UUID) -> None:
        await self._session.delete(AppUser).where(AppUser.id == end_user_id).execute()

    async def is_platform_admin(self, auth_user_id: UUID) -> bool:
        """Admin flags, a bound role, or a password (only Admin provisioning sets one) all mark an Admin User identity."""
        has_role = sa.select(AuthUserRole.user_id).where(AuthUserRole.user_id == AuthUser.id).exists()
        value = await (
            self._session.select(sa.or_(AuthUser.is_admin.is_(True), AuthUser.is_superuser.is_(True), AuthUser.password_hash.is_not(None), has_role))
            .where(AuthUser.id == auth_user_id)
            .fetchval()
        )
        return bool(value)

    async def delete_credential(self, auth_user_id: UUID) -> None:
        # Identity links, refresh tokens, and auth devices cascade, so the email and Google/Apple subjects can sign up afresh.
        await self._session.delete(AuthUser).where(AuthUser.id == auth_user_id).execute()

    async def revoke_session_family(self, *, auth_user_id: UUID, family_id: UUID) -> None:
        # Not RefreshTokenProvider.revoke_family: that commits mid-request and would split the deletion transaction.
        await (
            self._session.update(AuthRefreshToken)
            .values(revoked_at=datetime.now(UTC), revoked_reason="account_deleted")
            .where(AuthRefreshToken.user_id == auth_user_id)
            .where(AuthRefreshToken.family_id == family_id)
            .where(AuthRefreshToken.revoked_at.is_(None))
            .execute()
        )
