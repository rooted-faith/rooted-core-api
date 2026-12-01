"""SQLAlchemy-backed Fellowship repository."""

from datetime import datetime
from typing import Optional
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import aliased

from portal.domain.fellowship.constants import FELLOWSHIP_DISSOLVED_REASON, FellowshipDiscoverability, FellowshipRole, MembershipEndReason, leads_group
from portal.domain.fellowship.entities import Fellowship, FellowshipGroupSummary, FellowshipMembership, FellowshipMembershipSummary
from portal.libs.database import Session
from portal.models.fellowship import FellowshipFellowship
from portal.models.fellowship import FellowshipGroup as FellowshipGroupModel
from portal.models.fellowship import FellowshipMembership as FellowshipMembershipModel


class FellowshipRepository:
    """Persist Fellowships and memberships."""

    def __init__(self, session: Session):
        self._session = session

    async def insert_fellowship(self, payload: dict) -> None:
        await self._session.insert(FellowshipFellowship).values(payload).execute()

    async def get_by_id(self, fellowship_id: UUID) -> Optional[Fellowship]:
        return await (
            self._session.select(
                FellowshipFellowship.id,
                FellowshipFellowship.name,
                FellowshipFellowship.description,
                FellowshipFellowship.discoverability,
                FellowshipFellowship.is_deleted,
            )
            .where(FellowshipFellowship.id == fellowship_id)
            .where(FellowshipFellowship.is_deleted == False)
            .fetchrow(as_model=Fellowship)
        )

    async def update_fellowship(self, fellowship_id: UUID, values: dict) -> None:
        await (
            self._session.update(FellowshipFellowship)
            .values(**values)
            .where(FellowshipFellowship.id == fellowship_id)
            .where(FellowshipFellowship.is_deleted == False)
            .execute()
        )

    async def insert_membership(self, payload: dict) -> None:
        await self._session.insert(FellowshipMembershipModel).values(payload).execute()

    async def get_membership(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMembership]:
        return await (
            self._session.select(
                FellowshipMembershipModel.id,
                FellowshipMembershipModel.fellowship_id,
                FellowshipMembershipModel.user_id,
                FellowshipMembershipModel.role,
                FellowshipMembershipModel.covenant_accepted_at,
                FellowshipMembershipModel.group_id,
                FellowshipMembershipModel.is_deleted,
            )
            .where(FellowshipMembershipModel.fellowship_id == fellowship_id)
            .where(FellowshipMembershipModel.user_id == user_id)
            .where(FellowshipMembershipModel.is_deleted == False)
            .fetchrow(as_model=FellowshipMembership)
        )

    def _select_membership_summary(self):
        members = aliased(FellowshipMembershipModel)
        group_members = aliased(FellowshipMembershipModel)
        groups = aliased(FellowshipGroupModel)

        active_member_count = (
            sa.select(sa.func.count())
            .select_from(members)
            .where(members.fellowship_id == FellowshipFellowship.id)
            .where(members.is_deleted == False)
            .scalar_subquery()
        )
        operating_group_count = (
            sa.select(sa.func.count())
            .select_from(groups)
            .where(groups.fellowship_id == FellowshipFellowship.id)
            .where(groups.archived_at.is_(None))
            .where(groups.is_deleted == False)
            .scalar_subquery()
        )
        my_group_member_count = (
            sa.select(sa.func.count())
            .select_from(group_members)
            .where(group_members.group_id == FellowshipGroupModel.id)
            .where(group_members.is_deleted == False)
            .scalar_subquery()
        )
        return (
            self._session.select(
                FellowshipMembershipModel.fellowship_id,
                FellowshipFellowship.name,
                FellowshipFellowship.description,
                FellowshipFellowship.discoverability,
                FellowshipMembershipModel.role,
                FellowshipMembershipModel.covenant_accepted_at,
                active_member_count.label("active_member_count"),
                operating_group_count.label("operating_group_count"),
                FellowshipGroupModel.id.label("my_group_id"),
                FellowshipGroupModel.name.label("my_group_name"),
                my_group_member_count.label("my_group_member_count"),
            )
            .select_from(FellowshipMembershipModel)
            .join(FellowshipFellowship, FellowshipFellowship.id == FellowshipMembershipModel.fellowship_id)
            .outerjoin(
                FellowshipGroupModel,
                sa.and_(
                    FellowshipGroupModel.id == FellowshipMembershipModel.group_id,
                    FellowshipGroupModel.fellowship_id == FellowshipMembershipModel.fellowship_id,
                    FellowshipGroupModel.archived_at.is_(None),
                    FellowshipGroupModel.is_deleted == False,
                ),
            )
            .where(FellowshipMembershipModel.is_deleted == False)
            .where(FellowshipFellowship.is_deleted == False)
        )

    @staticmethod
    def _to_summary(row) -> FellowshipMembershipSummary:
        role = FellowshipRole(row["role"])
        my_group_id = row["my_group_id"]
        my_group = (
            None
            if my_group_id is None
            else FellowshipGroupSummary(
                id=my_group_id, name=row["my_group_name"], member_count=int(row["my_group_member_count"] or 0), is_group_leader=leads_group(role, my_group_id)
            )
        )
        return FellowshipMembershipSummary(
            fellowship_id=row["fellowship_id"],
            name=row["name"],
            description=row["description"],
            discoverability=FellowshipDiscoverability(row["discoverability"]),
            role=role,
            covenant_accepted_at=row["covenant_accepted_at"],
            active_member_count=int(row["active_member_count"] or 0),
            operating_group_count=int(row["operating_group_count"] or 0),
            my_group=my_group,
        )

    async def get_membership_summary(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMembershipSummary]:
        row = await (
            self._select_membership_summary()
            .where(FellowshipMembershipModel.fellowship_id == fellowship_id)
            .where(FellowshipMembershipModel.user_id == user_id)
            .fetchrow()
        )
        return None if row is None else self._to_summary(row)

    async def list_for_user(self, user_id: UUID) -> list[FellowshipMembershipSummary]:
        rows = await self._select_membership_summary().where(FellowshipMembershipModel.user_id == user_id).order_by(FellowshipFellowship.name).fetch()
        return [self._to_summary(row) for row in rows or []]

    async def count_active_members(self, fellowship_id: UUID) -> int:
        value = await (
            self._session.select(sa.func.count())
            .select_from(FellowshipMembershipModel)
            .where(FellowshipMembershipModel.fellowship_id == fellowship_id)
            .where(FellowshipMembershipModel.is_deleted == False)
            .fetchval()
        )
        return int(value or 0)

    async def admit_member_atomically(
        self, *, fellowship_id: UUID, user_id: UUID, role: str, max_active_members: int, covenant_accepted_at: Optional[datetime], membership_id: UUID
    ) -> bool:
        if not await self.lock_fellowship(fellowship_id):
            return False
        active_count = await self.count_active_members(fellowship_id)
        if active_count >= max_active_members:
            return False
        await self.insert_membership(
            {"id": membership_id, "fellowship_id": fellowship_id, "user_id": user_id, "role": role, "covenant_accepted_at": covenant_accepted_at}
        )
        return True

    async def lock_fellowship(self, fellowship_id: UUID) -> bool:
        lock_stmt = (
            sa.select(FellowshipFellowship.id).where(FellowshipFellowship.id == fellowship_id).where(FellowshipFellowship.is_deleted == False).with_for_update()
        )
        # Session fetch helpers run outside a transaction, where FOR UPDATE is released at once.
        # execute() opens the request transaction first, so the lock is held until commit/rollback.
        status = await self._session.execute(lock_stmt)
        return status == "SELECT 1"

    async def accept_covenant(self, *, fellowship_id: UUID, user_id: UUID, accepted_at: datetime) -> Optional[FellowshipMembership]:
        membership = await self.get_membership(fellowship_id=fellowship_id, user_id=user_id)
        if membership is None:
            return None
        if membership.covenant_accepted_at is None:
            await (
                self._session.update(FellowshipMembershipModel)
                .values(covenant_accepted_at=accepted_at)
                .where(FellowshipMembershipModel.id == membership.id)
                .where(FellowshipMembershipModel.is_deleted == False)
                .execute()
            )
            return await self.get_membership(fellowship_id=fellowship_id, user_id=user_id)
        return membership

    async def end_membership(self, *, membership_id: UUID, reason: MembershipEndReason) -> None:
        await (
            self._session.update(FellowshipMembershipModel)
            .values(is_deleted=True, delete_reason=reason.value)
            .where(FellowshipMembershipModel.id == membership_id)
            .where(FellowshipMembershipModel.is_deleted == False)
            .execute()
        )

    async def dissolve_fellowship(self, fellowship_id: UUID) -> None:
        await (
            self._session.update(FellowshipMembershipModel)
            .values(is_deleted=True, delete_reason=MembershipEndReason.DISSOLVED.value)
            .where(FellowshipMembershipModel.fellowship_id == fellowship_id)
            .where(FellowshipMembershipModel.is_deleted == False)
            .execute()
        )
        await (
            self._session.update(FellowshipFellowship)
            .values(is_deleted=True, delete_reason=FELLOWSHIP_DISSOLVED_REASON)
            .where(FellowshipFellowship.id == fellowship_id)
            .where(FellowshipFellowship.is_deleted == False)
            .execute()
        )
