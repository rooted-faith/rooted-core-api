"""Member care API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.fellowship.constants import CareRequestStatus, CareTrackingStatus


class UpdateCareTrackingRequest(BaseModel):
    """Set the follow-up state: pending, following_up, or completed."""

    status: str = Field(..., description="pending|following_up|completed")


class CareRequestResponse(BaseModel):
    """An open care request. Acknowledgement is a response to it, not a cancellation."""

    id: UUID
    status: CareRequestStatus
    requested_at: datetime = Field(..., serialization_alias="requestedAt")
    acknowledged_at: Optional[datetime] = Field(default=None, serialization_alias="acknowledgedAt")
    acknowledged_by_user_id: Optional[UUID] = Field(default=None, serialization_alias="acknowledgedByUserId")


class MyCareRequestResponse(BaseModel):
    """The caller's own open request, or null."""

    request: Optional[CareRequestResponse] = None


class CareTrackingResponse(BaseModel):
    """Manager follow-up state."""

    status: CareTrackingStatus
    identified_at: datetime = Field(..., serialization_alias="identifiedAt")
    identified_by_user_id: Optional[UUID] = Field(default=None, serialization_alias="identifiedByUserId")
    updated_at: datetime = Field(..., serialization_alias="updatedAt")
    updated_by_user_id: Optional[UUID] = Field(default=None, serialization_alias="updatedByUserId")


class CareRecordResponse(BaseModel):
    """One member's request and tracking, for care managers only."""

    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")
    group_id: Optional[UUID] = Field(default=None, serialization_alias="groupId")
    request: Optional[CareRequestResponse] = None
    tracking: Optional[CareTrackingResponse] = None


class CareRecordListResponse(BaseModel):
    """Care records within the caller's authority."""

    items: list[CareRecordResponse]
