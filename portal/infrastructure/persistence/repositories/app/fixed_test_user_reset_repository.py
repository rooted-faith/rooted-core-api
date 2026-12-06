"""
SQL for operational reset of the ten fixed test End users (ROO-226).

Kept strictly separate from ordinary self-requested Account deletion (ROO-148):
- Dissolves and physically purges Fellowships owned by the target test End users
  (including attributable already-dissolved Fellowships and shared content inside them).
- Removes ALL publications authored by the target test End users in non-owned Fellowships,
  including Announcements and Gatherings, plus invitations they issued and reports they filed.
- Hard-deletes target app.user and auth.user rows so the schema cascades private data,
  Preferences, memberships, devices, notifications, identity links, and refresh tokens.
"""

from datetime import datetime
from typing import Sequence
from uuid import UUID

import sqlalchemy as sa

from portal.domain.app.entities import FixedTestUserCredential
from portal.domain.fellowship.constants import FELLOWSHIP_DISSOLVED_REASON, ApplicationStatus, FellowshipRole, MembershipEndReason
from portal.libs.database import Session
from portal.models.app import AppUser, AppUserPreferences
from portal.models.auth import AuthUser, AuthUserRole
from portal.models.fellowship import (
    FellowshipApplication,
    FellowshipFellowship,
    FellowshipInvitation,
    FellowshipMembership,
    FellowshipPublication,
    FellowshipReport,
)


class FixedTestUserResetRepository:
    """Preflight and transactional purge queries for the fixed test End-user reset."""

    def __init__(self, session: Session):
        self._session = session

    async def list_existing_credentials(self, emails: Sequence[str]) -> list[FixedTestUserCredential]:
        normalized = [email.strip().lower() for email in emails]
        if not normalized:
            return []
        has_role = sa.select(AuthUserRole.user_id).where(AuthUserRole.user_id == AuthUser.id).exists()
        is_admin_identity = sa.or_(AuthUser.is_admin.is_(True), AuthUser.is_superuser.is_(True), AuthUser.password_hash.is_not(None), has_role)
        rows = await (
            self._session.select(
                AuthUser.id.label("auth_user_id"), AuthUser.email.label("email"), AppUser.id.label("end_user_id"), is_admin_identity.label("is_admin_identity")
            )
            .select_from(AuthUser)
            .outerjoin(AppUser, AppUser.auth_user_id == AuthUser.id)
            .where(sa.func.lower(AuthUser.email).in_(normalized))
            .order_by(AuthUser.email)
            .fetch(as_model=FixedTestUserCredential)
        )
        return rows or []

    async def list_owned_fellowship_ids(self, end_user_ids: Sequence[UUID]) -> list[UUID]:
        if not end_user_ids:
            return []
        # Include active Fellowships owned by a target AND already-dissolved Fellowships still
        # attributable to a target owner (dissolution preserves role='owner' with is_deleted=True).
        owned_condition = sa.or_(
            sa.and_(FellowshipFellowship.is_deleted == False, FellowshipMembership.is_deleted == False), FellowshipFellowship.is_deleted == True
        )
        rows = await (
            self._session.select(FellowshipFellowship.id)
            .select_from(FellowshipMembership)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipMembership.fellowship_id)
            .where(FellowshipMembership.user_id.in_(list(end_user_ids)))
            .where(FellowshipMembership.role == FellowshipRole.OWNER.value)
            .where(owned_condition)
            .distinct()
            .order_by(FellowshipFellowship.id)
            .fetchvals()
        )
        return list(rows or [])

    async def list_member_fellowship_ids(self, end_user_ids: Sequence[UUID]) -> list[UUID]:
        if not end_user_ids:
            return []
        rows = await (
            self._session.select(FellowshipMembership.fellowship_id)
            .select_from(FellowshipMembership)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipMembership.fellowship_id)
            .where(FellowshipMembership.user_id.in_(list(end_user_ids)))
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipFellowship.is_deleted == False)
            .distinct()
            .order_by(FellowshipMembership.fellowship_id)
            .fetchvals()
        )
        return list(rows or [])

    async def lock_fellowships(self, fellowship_ids: Sequence[UUID]) -> None:
        for fellowship_id in sorted(set(fellowship_ids)):
            await self._session.execute(sa.select(FellowshipFellowship.id).where(FellowshipFellowship.id == fellowship_id).with_for_update())

    async def lock_end_users(self, end_user_ids: Sequence[UUID]) -> None:
        for end_user_id in sorted(set(end_user_ids)):
            await self._session.execute(sa.select(AppUser.id).where(AppUser.id == end_user_id).with_for_update())

    async def dissolve_and_purge_owned_fellowships(self, fellowship_ids: Sequence[UUID], *, decided_at: datetime) -> None:
        target_ids = list(dict.fromkeys(fellowship_ids))
        if not target_ids:
            return

        # Apply dissolution semantics first: cancel pending applications, clear primary_fellowship_id
        # for all members (including surviving unrelated users), and mark active memberships/fellowships dissolved.
        await (
            self._session.update(FellowshipApplication)
            .values(status=ApplicationStatus.CANCELLED.value, decided_at=decided_at)
            .where(FellowshipApplication.fellowship_id.in_(target_ids))
            .where(FellowshipApplication.status == ApplicationStatus.PENDING.value)
            .where(FellowshipApplication.is_deleted == False)
            .execute()
        )
        await (
            self._session.update(AppUserPreferences)
            .values(primary_fellowship_id=None)
            .where(AppUserPreferences.primary_fellowship_id.in_(target_ids))
            .execute()
        )
        await (
            self._session.update(FellowshipMembership)
            .values(is_deleted=True, delete_reason=MembershipEndReason.DISSOLVED.value)
            .where(FellowshipMembership.fellowship_id.in_(target_ids))
            .where(FellowshipMembership.is_deleted == False)
            .execute()
        )
        await (
            self._session.update(FellowshipFellowship)
            .values(is_deleted=True, delete_reason=FELLOWSHIP_DISSOLVED_REASON)
            .where(FellowshipFellowship.id.in_(target_ids))
            .where(FellowshipFellowship.is_deleted == False)
            .execute()
        )

        # Delete memberships before deleting fellowships: membership(group_id, fellowship_id) references
        # group(id, fellowship_id) with NO ACTION, so cascading fellowship -> group could otherwise collide.
        await self._session.delete(FellowshipMembership).where(FellowshipMembership.fellowship_id.in_(target_ids)).execute()

        # Hard-delete the fellowships; DB cascades purge groups, invitations, applications, reentry restrictions,
        # publications, audience groups, comments, prayers, gatherings, rule versions, exceptions, RSVPs, and reports.
        await self._session.delete(FellowshipFellowship).where(FellowshipFellowship.id.in_(target_ids)).execute()

    async def purge_non_owned_contributions_and_identities(self, *, end_user_ids: Sequence[UUID], auth_user_ids: Sequence[UUID]) -> None:
        end_ids = list(dict.fromkeys(end_user_ids))
        auth_ids = list(dict.fromkeys(auth_user_ids))

        if end_ids:
            # Remove every publication authored by the targets (including Announcements and Gatherings)
            # across all statuses; dependent audience rows, comments, prayers, gathering rows, RSVPs,
            # and reports on these publications cascade with the parent.
            await self._session.delete(FellowshipPublication).where(FellowshipPublication.author_user_id.in_(end_ids)).execute()

            # Remove nullable creator/reporter rows authored by the targets rather than anonymizing them.
            await self._session.delete(FellowshipInvitation).where(FellowshipInvitation.created_by_user_id.in_(end_ids)).execute()
            await self._session.delete(FellowshipReport).where(FellowshipReport.reporter_user_id.in_(end_ids)).execute()

            # Hard-delete app.user rows; DB cascades purge Preferences, devotion data, push devices/notifications,
            # memberships (plus care, notification preferences, RSVPs), applications, reentry restrictions,
            # comments, prayers, and gathering RSVPs while preserving unrelated Fellowships and Awaiting Group Leader state.
            await self._session.delete(AppUser).where(AppUser.id.in_(end_ids)).execute()

        if auth_ids:
            # Hard-delete auth.user rows; DB cascades purge profiles, identity links, auth devices, refresh tokens, and roles.
            await self._session.delete(AuthUser).where(AuthUser.id.in_(auth_ids)).execute()
