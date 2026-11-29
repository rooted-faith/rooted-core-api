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
