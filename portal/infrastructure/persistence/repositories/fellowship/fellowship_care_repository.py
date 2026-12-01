"""SQLAlchemy-backed persistence for Member care requests and manager tracking."""

from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID

from portal.domain.fellowship.constants import CARE_TRACKING_CLEARED_REASON, CareRequestStatus, CareTrackingStatus
from portal.domain.fellowship.entities import FellowshipCareRequest, FellowshipCareTracking
from portal.libs.database import Session
from portal.models.fellowship import FellowshipCareRequest as FellowshipCareRequestModel
from portal.models.fellowship import FellowshipCareTracking as FellowshipCareTrackingModel
from portal.models.fellowship import FellowshipMembership


def _column_values(payload: dict) -> dict:
    """Store enum members by value; `str()` on a str-Enum would write its qualified name."""
    return {key: value.value if isinstance(value, Enum) else value for key, value in payload.items()}


class FellowshipCareRepository:
    """Persist care rows keyed by membership; every read joins the current (not soft-deleted) membership."""

    def __init__(self, session: Session):
        self._session = session

    def _select_open_request(self):
        return (
            self._session.select(
                FellowshipCareRequestModel.id,
                FellowshipCareRequestModel.membership_id,
                FellowshipCareRequestModel.status,
                FellowshipCareRequestModel.created_at,
                FellowshipCareRequestModel.cancelled_at,
                FellowshipCareRequestModel.acknowledged_at,
                FellowshipCareRequestModel.acknowledged_by_user_id,
            )
            .select_from(FellowshipCareRequestModel)
            .join(FellowshipMembership, FellowshipMembership.id == FellowshipCareRequestModel.membership_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipCareRequestModel.is_deleted == False)
            .where(FellowshipCareRequestModel.status == CareRequestStatus.OPEN.value)
        )

    def _select_tracking(self):
        return (
            self._session.select(
                FellowshipCareTrackingModel.id,
                FellowshipCareTrackingModel.membership_id,
                FellowshipCareTrackingModel.status,
                FellowshipCareTrackingModel.created_at,
                FellowshipCareTrackingModel.identified_by_user_id,
                FellowshipCareTrackingModel.status_updated_at,
                FellowshipCareTrackingModel.status_updated_by_user_id,
            )
            .select_from(FellowshipCareTrackingModel)
            .join(FellowshipMembership, FellowshipMembership.id == FellowshipCareTrackingModel.membership_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipCareTrackingModel.is_deleted == False)
        )

    async def get_open_request(self, membership_id: UUID) -> Optional[FellowshipCareRequest]:
        return await self._select_open_request().where(FellowshipCareRequestModel.membership_id == membership_id).fetchrow(as_model=FellowshipCareRequest)

    async def insert_request(self, payload: dict) -> None:
        await self._session.insert(FellowshipCareRequestModel).values(_column_values(payload)).execute()

    async def cancel_request(self, *, request_id: UUID, cancelled_at: datetime) -> None:
        await (
            self._session.update(FellowshipCareRequestModel)
            .values(status=CareRequestStatus.CANCELLED.value, cancelled_at=cancelled_at)
            .where(FellowshipCareRequestModel.id == request_id)
            .where(FellowshipCareRequestModel.status == CareRequestStatus.OPEN.value)
            .execute()
        )

    async def acknowledge_request(self, *, request_id: UUID, acknowledged_at: datetime, acknowledged_by_user_id: UUID) -> None:
        await (
            self._session.update(FellowshipCareRequestModel)
            .values(acknowledged_at=acknowledged_at, acknowledged_by_user_id=acknowledged_by_user_id)
            .where(FellowshipCareRequestModel.id == request_id)
            .where(FellowshipCareRequestModel.acknowledged_at.is_(None))
            .execute()
        )

    async def get_tracking(self, membership_id: UUID) -> Optional[FellowshipCareTracking]:
        return await self._select_tracking().where(FellowshipCareTrackingModel.membership_id == membership_id).fetchrow(as_model=FellowshipCareTracking)

    async def insert_tracking(self, payload: dict) -> None:
        await self._session.insert(FellowshipCareTrackingModel).values(_column_values(payload)).execute()

    async def update_tracking(self, *, tracking_id: UUID, status: CareTrackingStatus, updated_at: datetime, updated_by_user_id: UUID) -> None:
        await (
            self._session.update(FellowshipCareTrackingModel)
            .values(status=status.value, status_updated_at=updated_at, status_updated_by_user_id=updated_by_user_id)
            .where(FellowshipCareTrackingModel.id == tracking_id)
            .execute()
        )

    async def clear_tracking(self, *, tracking_id: UUID) -> None:
        await (
            self._session.update(FellowshipCareTrackingModel)
            .values(is_deleted=True, delete_reason=CARE_TRACKING_CLEARED_REASON)
            .where(FellowshipCareTrackingModel.id == tracking_id)
            .where(FellowshipCareTrackingModel.is_deleted == False)
            .execute()
        )

    async def list_open_requests(self, fellowship_id: UUID) -> list[FellowshipCareRequest]:
        rows = await self._select_open_request().where(FellowshipMembership.fellowship_id == fellowship_id).fetch(as_model=FellowshipCareRequest)
        return rows or []

    async def list_tracking(self, fellowship_id: UUID) -> list[FellowshipCareTracking]:
        rows = await self._select_tracking().where(FellowshipMembership.fellowship_id == fellowship_id).fetch(as_model=FellowshipCareTracking)
        return rows or []
