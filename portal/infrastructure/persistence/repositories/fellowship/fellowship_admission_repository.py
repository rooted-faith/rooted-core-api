"""SQLAlchemy-backed persistence for Fellowship invitations, applications, and reentry restrictions."""

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

import sqlalchemy as sa

from portal.domain.fellowship.constants import ApplicationStatus, InvitationAdmissionPolicy
from portal.domain.fellowship.entities import FellowshipApplication, FellowshipApplicationSummary, FellowshipInvitation, FellowshipRelation
from portal.domain.fellowship.entities import FellowshipReentryRestriction as FellowshipReentryRestrictionEntity
from portal.libs.database import Session
from portal.models.app import AppUserPreferences
from portal.models.fellowship import FellowshipApplication as FellowshipApplicationModel
from portal.models.fellowship import FellowshipFellowship, FellowshipMembership, FellowshipReentryRestriction
from portal.models.fellowship import FellowshipInvitation as FellowshipInvitationModel

_INVITATION_COLUMNS = (
    FellowshipInvitationModel.id,
    FellowshipInvitationModel.fellowship_id,
    FellowshipInvitationModel.name,
    FellowshipInvitationModel.token,
    FellowshipInvitationModel.admission_policy,
    FellowshipInvitationModel.validity,
    FellowshipInvitationModel.expires_at,
    FellowshipInvitationModel.revoked_at,
    FellowshipInvitationModel.created_at,
    FellowshipInvitationModel.created_by_user_id,
    AppUserPreferences.display_name.label("creator_display_name"),
    FellowshipInvitationModel.usage_count,
)


def _column_values(payload: dict, *, exclude: frozenset[str] = frozenset()) -> dict:
    """Store enum members by value; `str()` on a str-Enum would write its qualified name."""
    return {key: value.value if isinstance(value, Enum) else value for key, value in payload.items() if key not in exclude}


class FellowshipAdmissionRepository:
    """Persist invitations, applications, and reentry restrictions."""

    def __init__(self, session: Session):
        self._session = session

    def _select_invitation(self):
        return (
            self._session.select(*_INVITATION_COLUMNS)
            .select_from(FellowshipInvitationModel)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipInvitationModel.created_by_user_id)
            .where(FellowshipInvitationModel.is_deleted == False)
        )

    def _select_application(self):
        return (
            self._session.select(
                FellowshipApplicationModel.id,
                FellowshipApplicationModel.fellowship_id,
                FellowshipApplicationModel.invitation_id,
                FellowshipApplicationModel.user_id,
                AppUserPreferences.display_name,
                FellowshipApplicationModel.status,
                FellowshipApplicationModel.covenant_accepted_at,
                FellowshipApplicationModel.created_at,
                FellowshipApplicationModel.decided_at,
                FellowshipApplicationModel.decided_by_user_id,
            )
            .select_from(FellowshipApplicationModel)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipApplicationModel.user_id)
            .where(FellowshipApplicationModel.is_deleted == False)
        )

    async def insert_invitation(self, payload: dict) -> None:
        await self._session.insert(FellowshipInvitationModel).values(_column_values(payload, exclude=frozenset({"creator_display_name"}))).execute()

    async def get_invitation(self, *, fellowship_id: UUID, invitation_id: UUID) -> Optional[FellowshipInvitation]:
        return await (
            self._select_invitation()
            .where(FellowshipInvitationModel.id == invitation_id)
            .where(FellowshipInvitationModel.fellowship_id == fellowship_id)
            .fetchrow(as_model=FellowshipInvitation)
        )

    async def get_invitation_by_token(self, token: str) -> Optional[FellowshipInvitation]:
        return await self._select_invitation().where(FellowshipInvitationModel.token == token).fetchrow(as_model=FellowshipInvitation)

    async def list_active_invitations(self, fellowship_id: UUID, *, now: datetime) -> list[FellowshipInvitation]:
        rows = await (
            self._select_invitation()
            .where(FellowshipInvitationModel.fellowship_id == fellowship_id)
            .where(FellowshipInvitationModel.revoked_at.is_(None))
            .where(sa.or_(FellowshipInvitationModel.expires_at.is_(None), FellowshipInvitationModel.expires_at > now))
            .order_by(FellowshipInvitationModel.created_at.desc(), FellowshipInvitationModel.id.desc())
            .fetch(as_model=FellowshipInvitation)
        )
        return rows or []

    async def get_active_permanent_invitation(self, *, fellowship_id: UUID, admission_policy: InvitationAdmissionPolicy) -> Optional[FellowshipInvitation]:
        return await (
            self._select_invitation()
            .where(FellowshipInvitationModel.fellowship_id == fellowship_id)
            .where(FellowshipInvitationModel.admission_policy == admission_policy.value)
            .where(FellowshipInvitationModel.validity == "permanent")
            .where(FellowshipInvitationModel.revoked_at.is_(None))
            .fetchrow(as_model=FellowshipInvitation)
        )

    async def revoke_invitation(self, *, invitation_id: UUID, revoked_at: datetime, revoked_by_user_id: UUID) -> None:
        await (
            self._session.update(FellowshipInvitationModel)
            .values(revoked_at=revoked_at, revoked_by_user_id=revoked_by_user_id)
            .where(FellowshipInvitationModel.id == invitation_id)
            .where(FellowshipInvitationModel.revoked_at.is_(None))
            .execute()
        )

    async def increment_usage_count(self, invitation_id: UUID) -> None:
        await (
            self._session.update(FellowshipInvitationModel)
            .values(usage_count=FellowshipInvitationModel.usage_count + 1)
            .where(FellowshipInvitationModel.id == invitation_id)
            .execute()
        )

    async def insert_application(self, payload: dict) -> None:
        await self._session.insert(FellowshipApplicationModel).values(_column_values(payload, exclude=frozenset({"display_name"}))).execute()

    async def get_application(self, *, fellowship_id: UUID, application_id: UUID) -> Optional[FellowshipApplication]:
        return await (
            self._select_application()
            .where(FellowshipApplicationModel.id == application_id)
            .where(FellowshipApplicationModel.fellowship_id == fellowship_id)
            .fetchrow(as_model=FellowshipApplication)
        )

    async def get_application_of_user(self, *, application_id: UUID, user_id: UUID) -> Optional[FellowshipApplication]:
        return await (
            self._select_application()
            .where(FellowshipApplicationModel.id == application_id)
            .where(FellowshipApplicationModel.user_id == user_id)
            .fetchrow(as_model=FellowshipApplication)
        )

    async def get_pending_application(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipApplication]:
        return await (
            self._select_application()
            .where(FellowshipApplicationModel.fellowship_id == fellowship_id)
            .where(FellowshipApplicationModel.user_id == user_id)
            .where(FellowshipApplicationModel.status == ApplicationStatus.PENDING.value)
            .fetchrow(as_model=FellowshipApplication)
        )

    async def list_applications(self, *, fellowship_id: UUID, status: Optional[ApplicationStatus]) -> list[FellowshipApplication]:
        rows = await (
            self._select_application()
            .where(FellowshipApplicationModel.fellowship_id == fellowship_id)
            .where(status is not None, lambda: FellowshipApplicationModel.status == status.value)
            .order_by(FellowshipApplicationModel.created_at, FellowshipApplicationModel.id)
            .fetch(as_model=FellowshipApplication)
        )
        return rows or []

    async def list_latest_applications_of_user(self, user_id: UUID) -> list[FellowshipApplicationSummary]:
        settled_by_membership = sa.exists().where(
            FellowshipMembership.fellowship_id == FellowshipApplicationModel.fellowship_id,
            FellowshipMembership.user_id == FellowshipApplicationModel.user_id,
            sa.or_(FellowshipMembership.is_deleted == False, FellowshipMembership.created_at > FellowshipApplicationModel.created_at),
        )
        rows = await (
            self._session.select(
                FellowshipApplicationModel.id,
                FellowshipApplicationModel.fellowship_id,
                FellowshipFellowship.name.label("fellowship_name"),
                FellowshipApplicationModel.status,
                FellowshipApplicationModel.created_at,
                FellowshipApplicationModel.decided_at,
                FellowshipApplicationModel.applicant_dismissed_at,
            )
            .select_from(FellowshipApplicationModel)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipApplicationModel.fellowship_id)
            .distinct(FellowshipApplicationModel.fellowship_id)
            .where(FellowshipApplicationModel.user_id == user_id)
            .where(FellowshipApplicationModel.is_deleted == False)
            .where(FellowshipFellowship.is_deleted == False)
            .where(~settled_by_membership)
            .order_by(FellowshipApplicationModel.fellowship_id, FellowshipApplicationModel.created_at.desc(), FellowshipApplicationModel.id.desc())
            .fetch(as_model=FellowshipApplicationSummary)
        )
        return rows or []

    async def get_relation(self, *, fellowship_id: UUID, user_id: UUID) -> FellowshipRelation:
        membership = (
            sa.select(FellowshipMembership.created_at, FellowshipMembership.is_deleted)
            .where(FellowshipMembership.fellowship_id == fellowship_id)
            .where(FellowshipMembership.user_id == user_id)
            .order_by(FellowshipMembership.is_deleted, FellowshipMembership.created_at.desc())
            .limit(1)
            .subquery()
        )
        application = (
            sa.select(
                FellowshipApplicationModel.id,
                FellowshipApplicationModel.status,
                FellowshipApplicationModel.created_at,
                FellowshipApplicationModel.decided_by_user_id,
                FellowshipApplicationModel.applicant_dismissed_at,
            )
            .where(FellowshipApplicationModel.fellowship_id == fellowship_id)
            .where(FellowshipApplicationModel.user_id == user_id)
            .where(FellowshipApplicationModel.is_deleted == False)
            .order_by(FellowshipApplicationModel.created_at.desc(), FellowshipApplicationModel.id.desc())
            .limit(1)
            .subquery()
        )
        # One statement, so an approval that commits meanwhile is seen either entirely or not at all.
        relation = await (
            self._session.select(
                sa.literal(user_id, sa.UUID).label("user_id"),
                FellowshipFellowship.is_deleted.label("fellowship_is_dissolved"),
                membership.c.created_at.label("membership_began_at"),
                sa.func.coalesce(sa.not_(membership.c.is_deleted), sa.false()).label("membership_is_active"),
                application.c.id.label("application_id"),
                application.c.status.label("application_status"),
                application.c.created_at.label("application_created_at"),
                application.c.decided_by_user_id.label("application_decided_by_user_id"),
                application.c.applicant_dismissed_at.label("application_dismissed_at"),
            )
            .select_from(FellowshipFellowship)
            .outerjoin(membership, sa.true())
            .outerjoin(application, sa.true())
            .where(FellowshipFellowship.id == fellowship_id)
            .fetchrow(as_model=FellowshipRelation)
        )
        return relation or FellowshipRelation(user_id=user_id)

    async def decide_application(self, *, application_id: UUID, status: ApplicationStatus, decided_at: datetime, decided_by_user_id: Optional[UUID]) -> None:
        await (
            self._session.update(FellowshipApplicationModel)
            .values(status=status.value, decided_at=decided_at, decided_by_user_id=decided_by_user_id)
            .where(FellowshipApplicationModel.id == application_id)
            .where(FellowshipApplicationModel.status == ApplicationStatus.PENDING.value)
            .execute()
        )

    async def dismiss_rejected_application(self, *, application_id: UUID, dismissed_at: datetime) -> None:
        await (
            self._session.update(FellowshipApplicationModel)
            .values(applicant_dismissed_at=dismissed_at)
            .where(FellowshipApplicationModel.id == application_id)
            .where(FellowshipApplicationModel.status == ApplicationStatus.REJECTED.value)
            .where(FellowshipApplicationModel.applicant_dismissed_at.is_(None))
            .execute()
        )

    async def has_active_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID) -> bool:
        value = await (
            self._session.select(sa.func.count())
            .select_from(FellowshipReentryRestriction)
            .where(FellowshipReentryRestriction.fellowship_id == fellowship_id)
            .where(FellowshipReentryRestriction.user_id == user_id)
            .where(FellowshipReentryRestriction.lifted_at.is_(None))
            .where(FellowshipReentryRestriction.is_deleted == False)
            .fetchval()
        )
        return bool(value)

    async def insert_reentry_restriction(self, payload: dict) -> None:
        await self._session.insert(FellowshipReentryRestriction).values(_column_values(payload)).execute()

    async def list_reentry_restrictions(self, fellowship_id: UUID) -> list[FellowshipReentryRestrictionEntity]:
        rows = await (
            self._session.select(
                FellowshipReentryRestriction.id,
                FellowshipReentryRestriction.fellowship_id,
                FellowshipReentryRestriction.user_id,
                AppUserPreferences.display_name,
                FellowshipReentryRestriction.restricted_by_user_id,
                FellowshipReentryRestriction.created_at,
            )
            .select_from(FellowshipReentryRestriction)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipReentryRestriction.user_id)
            .where(FellowshipReentryRestriction.fellowship_id == fellowship_id)
            .where(FellowshipReentryRestriction.lifted_at.is_(None))
            .where(FellowshipReentryRestriction.is_deleted == False)
            .order_by(FellowshipReentryRestriction.created_at, FellowshipReentryRestriction.id)
            .fetch(as_model=FellowshipReentryRestrictionEntity)
        )
        return rows or []

    async def lift_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID, lifted_at: datetime, lifted_by_user_id: UUID) -> bool:
        status = await (
            self._session.update(FellowshipReentryRestriction)
            .values(lifted_at=lifted_at, lifted_by_user_id=lifted_by_user_id)
            .where(FellowshipReentryRestriction.fellowship_id == fellowship_id)
            .where(FellowshipReentryRestriction.user_id == user_id)
            .where(FellowshipReentryRestriction.lifted_at.is_(None))
            .where(FellowshipReentryRestriction.is_deleted == False)
            .execute()
        )
        # The partial unique index allows at most one active restriction per person, so a lift touches 0 or 1 rows.
        return status == "UPDATE 1"

    async def cancel_pending_applications(self, *, fellowship_id: UUID, decided_at: datetime) -> None:
        await (
            self._session.update(FellowshipApplicationModel)
            .values(status=ApplicationStatus.CANCELLED.value, decided_at=decided_at)
            .where(FellowshipApplicationModel.fellowship_id == fellowship_id)
            .where(FellowshipApplicationModel.status == ApplicationStatus.PENDING.value)
            .where(FellowshipApplicationModel.is_deleted == False)
            .execute()
        )
