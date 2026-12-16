"""Fellowship invitation and admission API serializers (camelCase JSON via serialization_alias)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.serializers.apis.v1.fellowship import FellowshipResponse


class IssueInvitationRequest(BaseModel):
    """Issue a reusable Fellowship invitation.

    `name` is optional (ROO-221). When sent, length limits are enforced after trimming (1–40).
    Wire max length leaves room for surrounding whitespace for legacy clients.
    """

    admission_policy: str = Field(..., description="direct | approval")
    validity: str = Field(default="7d", description="7d | 30d | permanent (default 7d)")
    name: Optional[str] = Field(default=None, max_length=80, description="Optional legacy label; 1–40 after trim when provided")


class InvitationCreatorResponse(BaseModel):
    """Issuing Owner/Admin metadata for management views."""

    user_id: Optional[UUID] = Field(default=None, serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")


class InvitationResponse(BaseModel):
    """Invitation for Owners/Admins; the link and QR code both carry `token`."""

    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    name: Optional[str] = None
    token: str
    admission_policy: str = Field(..., serialization_alias="admissionPolicy")
    validity: str
    status: str = Field(..., description="active | expired | revoked")
    expires_at: Optional[datetime] = Field(default=None, serialization_alias="expiresAt")
    revoked_at: Optional[datetime] = Field(default=None, serialization_alias="revokedAt")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    creator: InvitationCreatorResponse
    usage_count: int = Field(..., serialization_alias="usageCount")


class InvitationListResponse(BaseModel):
    """Active invitations of one Fellowship, newest first."""

    items: list[InvitationResponse]


class InvitationPreviewResponse(BaseModel):
    """Invitee view of an invitation; contains no credentials beyond the token the caller already holds."""

    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    fellowship_name: str = Field(..., serialization_alias="fellowshipName")
    fellowship_description: Optional[str] = Field(default=None, serialization_alias="fellowshipDescription")
    admission_policy: str = Field(..., serialization_alias="admissionPolicy")
    expires_at: Optional[datetime] = Field(default=None, serialization_alias="expiresAt")
    viewer_state: str = Field(..., serialization_alias="viewerState", description="can_join | member | pending_application | reentry_restricted")


class JoinByInvitationRequest(BaseModel):
    """Accept an invitation; the Covenant must be accepted explicitly."""

    covenant_accepted: bool = Field(...)


class ApplicationResponse(BaseModel):
    """Admission application."""

    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    user_id: UUID = Field(..., serialization_alias="userId")
    display_name: Optional[str] = Field(default=None, serialization_alias="displayName")
    status: str = Field(..., description="pending | approved | rejected | cancelled")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    decided_at: Optional[datetime] = Field(default=None, serialization_alias="decidedAt")


class ApplicationListResponse(BaseModel):
    """Applications of one Fellowship, oldest first."""

    items: list[ApplicationResponse]


class MyApplicationResponse(BaseModel):
    """The caller's own latest application to one Fellowship."""

    id: UUID
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    fellowship_name: str = Field(..., serialization_alias="fellowshipName")
    status: str = Field(..., description="pending | rejected")
    created_at: datetime = Field(..., serialization_alias="createdAt")
    decided_at: Optional[datetime] = Field(default=None, serialization_alias="decidedAt")


class MyApplicationListResponse(BaseModel):
    """The caller's pending applications, then rejected results."""

    items: list[MyApplicationResponse]


class MyFellowshipStatusResponse(BaseModel):
    """What one Fellowship is to the caller now."""

    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    status: str = Field(..., description="member | pending | rejected | dismissed | withdrawn | membership_ended | dissolved | unavailable")
    application_id: Optional[UUID] = Field(default=None, serialization_alias="applicationId", description="Only for pending and rejected")


class AdmissionResponse(BaseModel):
    """`admitted` carries `fellowship`; `pending_approval` carries `application`."""

    outcome: str = Field(..., description="admitted | pending_approval")
    fellowship: Optional[FellowshipResponse] = None
    application: Optional[ApplicationResponse] = None
