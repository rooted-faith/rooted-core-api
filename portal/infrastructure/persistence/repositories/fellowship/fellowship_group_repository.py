"""SQLAlchemy-backed persistence for Groups, Group affiliation, and Fellowship roles."""

from datetime import datetime
from typing import Optional
from uuid import UUID

import sqlalchemy as sa

from portal.domain.fellowship.constants import GROUP_LEADING_ROLES, FellowshipRole
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember
from portal.libs.database import Session
from portal.models.app import AppUserPreferences
from portal.models.fellowship import FellowshipGroup as FellowshipGroupModel
from portal.models.fellowship import FellowshipMembership


class FellowshipGroupRepository:
    """Persist Groups and the role/Group columns of active memberships."""

    def __init__(self, session: Session):
        self._session = session

    def _select_group(self):
        return self._session.select(
            FellowshipGroupModel.id,
            FellowshipGroupModel.fellowship_id,
            FellowshipGroupModel.name,
            FellowshipGroupModel.archived_at,
            FellowshipGroupModel.created_at,
        ).where(FellowshipGroupModel.is_deleted == False)

    def _select_member(self):
        return (
            self._session.select(
                FellowshipMembership.id.label("membership_id"),
                FellowshipMembership.fellowship_id,
                FellowshipMembership.user_id,
                AppUserPreferences.display_name,
                FellowshipMembership.role,
                FellowshipMembership.group_id,
                FellowshipMembership.created_at.label("joined_at"),
            )
            .select_from(FellowshipMembership)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipMembership.user_id)
            .where(FellowshipMembership.is_deleted == False)
        )

    async def insert_group(self, payload: dict) -> None:
        await self._session.insert(FellowshipGroupModel).values(payload).execute()

    async def get_group(self, *, fellowship_id: UUID, group_id: UUID) -> Optional[FellowshipGroup]:
        return await (
            self._select_group()
            .where(FellowshipGroupModel.id == group_id)
            .where(FellowshipGroupModel.fellowship_id == fellowship_id)
            .fetchrow(as_model=FellowshipGroup)
        )

    async def list_groups(self, fellowship_id: UUID) -> list[FellowshipGroup]:
        rows = await (
            self._select_group()
            .where(FellowshipGroupModel.fellowship_id == fellowship_id)
            .order_by(FellowshipGroupModel.created_at, FellowshipGroupModel.id)
            .fetch(as_model=FellowshipGroup)
        )
        return rows or []

    async def list_members(self, fellowship_id: UUID) -> list[FellowshipMember]:
        rows = await self._select_member().where(FellowshipMembership.fellowship_id == fellowship_id).fetch(as_model=FellowshipMember)
        return rows or []

    async def get_member(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMember]:
        return await (
            self._select_member()
            .where(FellowshipMembership.fellowship_id == fellowship_id)
            .where(FellowshipMembership.user_id == user_id)
            .fetchrow(as_model=FellowshipMember)
        )

    async def _count_in_group(self, group_id: UUID, *, leaders_only: bool) -> int:
        value = await (
            self._session.select(sa.func.count())
            .select_from(FellowshipMembership)
            .where(FellowshipMembership.group_id == group_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(leaders_only, lambda: FellowshipMembership.role.in_([role.value for role in GROUP_LEADING_ROLES]))
            .fetchval()
        )
        return int(value or 0)

    async def count_group_members(self, group_id: UUID) -> int:
        return await self._count_in_group(group_id, leaders_only=False)

    async def count_group_leaders(self, group_id: UUID) -> int:
        return await self._count_in_group(group_id, leaders_only=True)

    async def update_member(self, *, membership_id: UUID, role: FellowshipRole, group_id: Optional[UUID]) -> None:
        await (
            self._session.update(FellowshipMembership)
            .values(role=role.value, group_id=group_id)
            .where(FellowshipMembership.id == membership_id)
            .where(FellowshipMembership.is_deleted == False)
            .execute()
        )

    async def archive_group(self, *, group_id: UUID, archived_at: datetime) -> None:
        await (
            self._session.update(FellowshipGroupModel)
            .values(archived_at=archived_at)
            .where(FellowshipGroupModel.id == group_id)
            .where(FellowshipGroupModel.archived_at.is_(None))
            .where(FellowshipGroupModel.is_deleted == False)
            .execute()
        )

    async def release_group_members(self, group_id: UUID) -> None:
        await (
            self._session.update(FellowshipMembership)
            .values(
                group_id=None,
                role=sa.case((FellowshipMembership.role == FellowshipRole.GROUP_LEADER.value, FellowshipRole.MEMBER.value), else_=FellowshipMembership.role),
            )
            .where(FellowshipMembership.group_id == group_id)
            .where(FellowshipMembership.is_deleted == False)
            .execute()
        )
