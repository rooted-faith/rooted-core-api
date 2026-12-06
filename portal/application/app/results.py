"""
Results for End user / identity provisioning.
"""

from datetime import time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.app.constants import WeekStart
from portal.domain.app.entities import ContributionCounts, GroupAwaitingLeader, OtpTestPolicySyncOutcome, OwnedFellowship


class ProvisionIdentityResult(BaseModel):
    """Outcome of credential (+ optional End user) provisioning."""

    auth_user_id: UUID = Field(...)
    end_user_id: Optional[UUID] = Field(default=None, description="app.user.id when create_end_user was True; None for admin-only")


class PreferencesResult(BaseModel):
    """Current synced Preferences for one End user."""

    display_name: str = Field(...)
    theme: str = Field(...)
    font_scale: str = Field(...)
    bible_version: str = Field(...)
    stage: Optional[str] = Field(default=None)
    reminder_time: Optional[time] = Field(default=None)
    reminder_enabled: bool = Field(...)
    week_start: WeekStart = Field(...)


class AccountDeletionImpactResult(BaseModel):
    """What deleting the caller's account would do, for the confirmation screen (ROO-148)."""

    can_delete: bool = Field(..., description="False while the End user still owns an operating Fellowship")
    owned_fellowships: list[OwnedFellowship] = Field(default_factory=list)
    groups_awaiting_leader: list[GroupAwaitingLeader] = Field(default_factory=list)
    contributions: ContributionCounts


class ProvisionedFixedTestUser(BaseModel):
    """One recreated or newly created identity from the fixed test End-user reset."""

    email: str
    display_name: str
    auth_user_id: UUID
    end_user_id: UUID
    replaced: bool = False


class FixedTestUsersResetResult(BaseModel):
    """Outcome of the database-reset and Remote Config synchronization phases for the ten fixed test End users."""

    environment: str
    firebase_project_id: str
    bible_version: str
    users: list[ProvisionedFixedTestUser]
    dissolved_fellowship_count: int = 0
    otp_challenges_cleared: bool = False
    remote_config_sync: Optional[OtpTestPolicySyncOutcome] = None
    remote_config_error: Optional[str] = None
