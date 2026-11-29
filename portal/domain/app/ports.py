"""
Ports for End user identity and Preferences persistence.
"""

from typing import Optional, Protocol
from uuid import UUID

from portal.domain.app.entities import EndUser, UserPreferences


class EndUserRepositoryPort(Protocol):
    """Persist End user rows keyed by app.user.id."""

    async def create_end_user(self, *, end_user_id: UUID, auth_user_id: UUID) -> EndUser: ...

    async def get_by_auth_user_id(self, auth_user_id: UUID) -> Optional[EndUser]: ...

    async def get_by_id(self, end_user_id: UUID) -> Optional[EndUser]: ...


class PreferencesRepositoryPort(Protocol):
    """Persist 1:1 Preferences for an End user."""

    async def create_preferences(self, preferences: UserPreferences) -> UserPreferences: ...

    async def get_by_user_id(self, user_id: UUID) -> Optional[UserPreferences]: ...

    async def update_preferences(self, user_id: UUID, values: dict[str, object]) -> Optional[UserPreferences]: ...

    async def clear_primary_fellowship(self, *, fellowship_id: UUID, user_id: Optional[UUID] = None) -> None:
        """Null `primary_fellowship_id` where it names this Fellowship, for one End user or all when `user_id` is None."""
        ...
