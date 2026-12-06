"""
End user and Preferences domain entities.

Product rows key off EndUser.id (app.user.id), not auth.user.id.
"""

from datetime import time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.app.constants import WeekStart
from portal.domain.common.mixins import UUIDBaseModel


class EndUser(UUIDBaseModel):
    """Product End user identity — separate UUID from the auth credential."""

    auth_user_id: UUID = Field(..., description="FK to auth.user credential row")


class UserPreferences(UUIDBaseModel):
    """1:1 Preferences for an End user (presentation / reminder settings)."""

    user_id: UUID = Field(..., description="FK to app.user.id (End user), not auth.user")
    display_name: str = Field(...)
    theme: str = Field(default="system")
    font_scale: str = Field(default="M")
    # YouVersion Bible ID; not a hard FK to bible.versions.
    bible_version: str = Field(default="111")
    stage: Optional[str] = Field(default=None)
    reminder_time: Optional[time] = Field(default=None)
    reminder_enabled: bool = Field(default=False)
    week_start: WeekStart = Field(default="sunday")
    primary_fellowship_id: Optional[UUID] = Field(
        default=None, description="Account-synced Primary Fellowship; browsing another Fellowship does not change this"
    )


class OwnedFellowship(BaseModel):
    """An operating Fellowship the End user owns; its ownership must be transferred or the Fellowship dissolved before deletion."""

    id: UUID
    name: str


class GroupAwaitingLeader(BaseModel):
    """An operating Group the End user is the last Group Leader of; deletion leaves it Awaiting Group Leader."""

    fellowship_id: UUID
    fellowship_name: str
    group_id: UUID
    group_name: str


class ContributionCounts(BaseModel):
    """The End user's readable Fellowship contributions: the personal ones deletion removes, the community ones it keeps."""

    posts: int = 0
    shares: int = 0
    prayer_requests: int = 0
    comments: int = 0
    announcements: int = 0
    gatherings: int = 0


class FixedTestUserCredential(BaseModel):
    """Existing credential matched to one of the fixed test End-user emails during reset preflight."""

    auth_user_id: UUID
    email: str
    end_user_id: Optional[UUID] = None
    is_admin_identity: bool = False


class OtpTestPolicySyncOutcome(BaseModel):
    """Result of publishing the synchronized OTP test-passcode policy to Firebase Remote Config."""

    project_id: str
    etag: str
    version_number: Optional[str] = None
    allowlist_count: int = 0
    added_emails: list[str] = Field(default_factory=list)
    test_mode_enabled: bool = True
