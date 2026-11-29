"""Departure, removal, reentry restriction, and dissolution API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ReentryRestrictionResponse(BaseModel):
    """A removed person who cannot rejoin through an invitation until the restriction is lifted."""

    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")
    restricted_at: datetime = Field(..., serialization_alias="restrictedAt")
    restricted_by_user_id: Optional[UUID] = Field(default=None, serialization_alias="restrictedByUserId")


class ReentryRestrictionListResponse(BaseModel):
    """Active reentry restrictions."""

    items: list[ReentryRestrictionResponse]
