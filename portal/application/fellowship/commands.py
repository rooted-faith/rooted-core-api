"""Fellowship application commands."""

from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class CreateFellowshipCommand(BaseModel):
    """Create a Fellowship; Covenant must be accepted explicitly by the client."""

    name: str = Field(..., min_length=1, max_length=100)
    discoverability: str = Field(default="private")
    covenant_accepted: bool = Field(...)


class AcceptCovenantCommand(BaseModel):
    """Explicit Covenant acceptance for an existing membership."""

    fellowship_id: UUID


class SetPrimaryFellowshipCommand(BaseModel):
    """Set the account-synced Primary Fellowship preference."""

    fellowship_id: Optional[UUID] = None


class AdmitMemberCommand(BaseModel):
    """Admit an End user into a Fellowship subject to capacity."""

    fellowship_id: UUID
    user_id: UUID
    role: str = "member"
    covenant_accepted: bool = False


class IssueInvitationCommand(BaseModel):
    """Owner/Admin issues a reusable invitation to the Fellowship (never to a Group)."""

    fellowship_id: UUID
    admission_policy: str
    validity: str = "7d"


class JoinByInvitationCommand(BaseModel):
    """Invitee accepts an invitation; Covenant acceptance must be explicit."""

    token: str
    covenant_accepted: bool


class CreateGroupCommand(BaseModel):
    """Owner/Admin creates a Group with its first Group Leader, who must be an Unassigned Member."""

    fellowship_id: UUID
    name: str = Field(..., min_length=1, max_length=100)
    leader_user_id: UUID


class AssignGroupMemberCommand(BaseModel):
    """Owner/Admin places an Unassigned Member (possibly themselves) into a Group."""

    fellowship_id: UUID
    group_id: UUID
    user_id: UUID


class TransferGroupMemberCommand(BaseModel):
    """Owner/Admin moves a member to another Group of the same Fellowship, or out of Groups (`group_id` None)."""

    fellowship_id: UUID
    user_id: UUID
    group_id: Optional[UUID] = None


class ChangeMemberRoleCommand(BaseModel):
    """Change another person's role; the Owner role only moves through ownership transfer."""

    fellowship_id: UUID
    user_id: UUID
    role: str


class TransferOwnershipCommand(BaseModel):
    """The Owner hands ownership to another member and becomes an Admin."""

    fellowship_id: UUID
    new_owner_user_id: UUID


class MemberFilter(BaseModel):
    """Member list filters; they narrow the caller's authorized view, never widen it."""

    name: Optional[str] = None
    role: Optional[str] = None
    group_id: Optional[UUID] = None
    unassigned: Optional[bool] = None
