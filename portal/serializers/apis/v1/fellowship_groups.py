"""Group administration, role, and ownership API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

_VISIBLE_SCOPE_DESCRIPTION = "fellowship (Owner/Admin: everyone) | group (only the caller's Group) | none (Unassigned: no entries)"


class CreateGroupRequest(BaseModel):
    """Create a Group with its first Group Leader (an Unassigned Member, possibly the caller)."""

    name: str = Field(..., min_length=1, max_length=100)
    leader_user_id: UUID = Field(..., description="End user id of an Unassigned Member of this Fellowship")


class AssignGroupMemberRequest(BaseModel):
    """Place an Unassigned Member in this Group."""

    user_id: UUID = Field(..., description="End user id of an Unassigned Member of this Fellowship")


class TransferGroupMemberRequest(BaseModel):
    """Move a member to another Group of this Fellowship, or out of Groups with `group_id: null`."""

    group_id: Optional[UUID] = Field(..., description="Target Group id, or null to make the member Unassigned")


class ChangeMemberRoleRequest(BaseModel):
    """New role for another member. `owner` is not accepted; use ownership transfer."""

    role: str = Field(..., description="admin | group_leader | member")


class TransferOwnershipRequest(BaseModel):
    """Hand ownership to another member; the caller becomes an Admin."""

    new_owner_user_id: UUID


class MemberResponse(BaseModel):
    """Fellowship member for Member and Group administration."""

    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")
    role: str = Field(..., description="owner | admin | group_leader | member")
    group_id: Optional[UUID] = Field(default=None, serialization_alias="groupId")
    group_name: Optional[str] = Field(default=None, serialization_alias="groupName")
    is_group_leader: bool = Field(..., serialization_alias="isGroupLeader", description="True for a Group Leader, or an Owner/Admin in a Group")
    joined_at: datetime = Field(..., serialization_alias="joinedAt")


class MemberListResponse(BaseModel):
    """Members the caller may read, matching the filters. Never a member count: the list may be scoped."""

    items: list[MemberResponse]
    visible_scope: str = Field(..., serialization_alias="visibleScope", description=_VISIBLE_SCOPE_DESCRIPTION)


class GroupLeaderResponse(BaseModel):
    """Person with Group Leader responsibility."""

    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class GroupResponse(BaseModel):
    """Group summary."""

    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    name: str
    status: str = Field(..., description="active | archived")
    member_count: int = Field(..., serialization_alias="memberCount")
    max_members: int = Field(..., serialization_alias="maxMembers")
    leaders: list[GroupLeaderResponse]
    awaiting_group_leader: bool = Field(..., serialization_alias="awaitingGroupLeader")
    created_at: datetime = Field(..., serialization_alias="createdAt")


class GroupListResponse(BaseModel):
    """Groups the caller may read, matching the filters, oldest first."""

    items: list[GroupResponse]
    visible_scope: str = Field(..., serialization_alias="visibleScope", description=_VISIBLE_SCOPE_DESCRIPTION)


class GroupDetailResponse(GroupResponse):
    """Group with its current members."""

    members: list[MemberResponse]


class OwnershipTransferResponse(BaseModel):
    """Both sides of an ownership handover."""

    previous_owner: MemberResponse = Field(..., serialization_alias="previousOwner")
    owner: MemberResponse
