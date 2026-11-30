"""Per-Fellowship notification preference serializers (camelCase JSON via serialization_alias)."""

from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class UpdateNotificationPreferencesRequest(BaseModel):
    """Change some switches; anything omitted keeps its current value. Unknown fields are refused, not ignored."""

    model_config = ConfigDict(extra="forbid")

    paused: Optional[bool] = Field(default=None, description="Pause every push from this Fellowship without changing access")
    categories: dict[str, bool] = Field(default_factory=dict, description="Category name → enabled, e.g. {\"comments\": false}")


class NotificationCategorySettingResponse(BaseModel):
    """One switch the caller's current role receives."""

    category: str
    enabled: bool


class NotificationPreferencesResponse(BaseModel):
    """The caller's push choices for one Fellowship. Not an inbox: there is no read/unread state."""

    fellowship_id: UUID = Field(..., serialization_alias="fellowshipId")
    paused: bool
    categories: list[NotificationCategorySettingResponse]
