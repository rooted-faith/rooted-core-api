"""Fellowship domain entities."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.domain.fellowship.constants import (
    ApplicationStatus,
    FellowshipDiscoverability,
    FellowshipRole,
    InvitationAdmissionPolicy,
    InvitationStatus,
    InvitationValidity,
)


class Fellowship(BaseModel):
    """Invitation-based community that may contain Groups."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    discoverability: FellowshipDiscoverability
    is_deleted: bool = False


class FellowshipMembership(BaseModel):
    """An End user's participation in one Fellowship."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    user_id: UUID
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    is_deleted: bool = False


class FellowshipMembershipSummary(BaseModel):
    """Membership plus Fellowship fields for list/detail reads."""

    model_config = ConfigDict(from_attributes=True)

    fellowship_id: UUID
    name: str
    discoverability: FellowshipDiscoverability
    role: FellowshipRole
    covenant_accepted_at: Optional[datetime] = None
    is_primary: bool = False


class FellowshipInvitation(BaseModel):
    """Reusable invitation; its link and QR code carry the same token."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    token: str
    admission_policy: InvitationAdmissionPolicy
    validity: InvitationValidity
    expires_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime
    created_by_user_id: Optional[UUID] = None

    def status_at(self, now: datetime) -> InvitationStatus:
        """Revocation wins over expiry; a permanent invitation never expires."""
        if self.revoked_at is not None:
            return InvitationStatus.REVOKED
        if self.expires_at is not None and self.expires_at <= now:
            return InvitationStatus.EXPIRED
        return InvitationStatus.ACTIVE


class FellowshipApplication(BaseModel):
    """An invitee's request to be admitted through an approval invitation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    fellowship_id: UUID
    invitation_id: Optional[UUID] = None
    user_id: UUID
    display_name: Optional[str] = None
    status: ApplicationStatus
    covenant_accepted_at: datetime
    created_at: datetime
    decided_at: Optional[datetime] = None
    decided_by_user_id: Optional[UUID] = None
