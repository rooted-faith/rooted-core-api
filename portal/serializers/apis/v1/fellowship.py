"""Member Fellowship API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CreateFellowshipRequest(BaseModel):
    """Create a Fellowship; Covenant acceptance must be explicit.

    Length limits are enforced after trimming in FellowshipService (1–30 name, ≤300 description).
    Wire max lengths leave room for surrounding whitespace.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=400)
    discoverability: str = Field(default="private")
    covenant_accepted: bool = Field(...)


class UpdateFellowshipSettingsRequest(BaseModel):
    """Owner/Admin partial update of Fellowship settings. Omitted fields stay unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=400)
    discoverability: Optional[str] = None


class SetPrimaryFellowshipRequest(BaseModel):
    """Set or clear the account-synced Primary Fellowship."""

    fellowship_id: Optional[UUID] = Field(default=None)


class FellowshipCapacityResponse(BaseModel):
    """Live system-setting capacity limits for Fellowships and Groups."""

    max_active_members: int = Field(..., serialization_alias="maxActiveMembers")
    max_group_members: int = Field(..., serialization_alias="maxGroupMembers")


class MyGroupResponse(BaseModel):
    """Caller's own operating Group summary."""

    id: UUID
    name: str
    member_count: int = Field(..., serialization_alias="memberCount")
    is_group_leader: bool = Field(..., serialization_alias="isGroupLeader")


class FellowshipResponse(BaseModel):
    """Fellowship detail for a member."""

    id: UUID
    name: str
    description: Optional[str] = None
    discoverability: str
    role: str
    covenant_accepted_at: Optional[datetime] = Field(default=None, serialization_alias="covenantAcceptedAt")
    is_primary: bool = Field(..., serialization_alias="isPrimary")
    active_member_count: int = Field(..., serialization_alias="activeMemberCount")
    operating_group_count: int = Field(..., serialization_alias="operatingGroupCount")
    capacity: FellowshipCapacityResponse
    my_group: Optional[MyGroupResponse] = Field(default=None, serialization_alias="myGroup")


class FellowshipListResponse(BaseModel):
    """Fellowships the caller belongs to."""

    items: list[FellowshipResponse]
    primary_fellowship_id: Optional[UUID] = Field(default=None, serialization_alias="primaryFellowshipId")
