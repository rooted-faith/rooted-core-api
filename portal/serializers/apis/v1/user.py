"""
Member End user serializers (camelCase JSON via serialization_alias).
"""

from datetime import time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from portal.domain.app.constants import WeekStart


class MemberPreferences(BaseModel):
    """Synced End-user Preferences."""

    display_name: str = Field(..., serialization_alias="displayName")
    theme: str = Field(...)
    font_scale: str = Field(..., serialization_alias="fontScale")
    bible_version: str = Field(..., serialization_alias="bibleVersion")
    stage: Optional[str] = Field(default=None)
    reminder_time: Optional[time] = Field(default=None, serialization_alias="reminderTime")
    reminder_enabled: bool = Field(..., serialization_alias="reminderEnabled")
    week_start: WeekStart = Field(..., serialization_alias="weekStart")


class UpdateMemberPreferences(BaseModel):
    """Partial Preferences update; omitted fields remain unchanged."""

    display_name: Optional[str] = Field(default=None)
    theme: Optional[str] = Field(default=None)
    font_scale: Optional[str] = Field(default=None)
    bible_version: Optional[str] = Field(default=None)
    stage: Optional[str] = Field(default=None)
    reminder_time: Optional[time] = Field(default=None)
    reminder_enabled: Optional[bool] = Field(default=None)
    week_start: Optional[WeekStart] = Field(default=None)

    @field_validator("bible_version")
    @classmethod
    def bible_version_must_not_be_null(cls, value: Optional[str]) -> str:
        if value is None:
            raise ValueError("bible_version must be an active YouVersion Bible ID")
        return value

    @field_validator("week_start")
    @classmethod
    def week_start_must_not_be_null(cls, value: Optional[WeekStart]) -> WeekStart:
        if value is None:
            raise ValueError("week_start must be sunday or monday")
        return value


class OwnedFellowshipResponse(BaseModel):
    id: UUID
    name: str


class GroupAwaitingLeaderResponse(BaseModel):
    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    fellowship_name: str = Field(..., serialization_alias="fellowshipName")
    group_id: UUID = Field(..., serialization_alias="groupId")
    group_name: str = Field(..., serialization_alias="groupName")


class RemovedContributionsResponse(BaseModel):
    """Personal contributions deletion removes, counted where other people can still read them."""

    posts: int
    shares: int
    prayer_requests: int = Field(..., serialization_alias="prayerRequests")
    comments: int


class RetainedContributionsResponse(BaseModel):
    """Community records that stay, with their audiences unchanged and the author shown as a deleted account."""

    announcements: int
    gatherings: int


class AccountDeletionImpactResponse(BaseModel):
    can_delete: bool = Field(..., serialization_alias="canDelete", description="False while the caller owns an operating Fellowship")
    owned_fellowships: list[OwnedFellowshipResponse] = Field(
        ..., serialization_alias="ownedFellowships", description="Transfer ownership or dissolve each one before deleting"
    )
    groups_awaiting_leader: list[GroupAwaitingLeaderResponse] = Field(
        ...,
        serialization_alias="groupsAwaitingLeader",
        description="Operating Groups the caller is the last Group Leader of; they stay, Awaiting Group Leader. Not a blocker",
    )
    removed: RemovedContributionsResponse
    retained: RetainedContributionsResponse
