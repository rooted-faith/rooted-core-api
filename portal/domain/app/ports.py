"""
Ports for End user identity and Preferences persistence.
"""

from typing import Optional, Protocol
from uuid import UUID

from portal.domain.app.entities import ContributionCounts, EndUser, GroupAwaitingLeader, OwnedFellowship, UserPreferences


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


class AccountDeletionRepositoryPort(Protocol):
    """Read deletion prerequisites and delete one End user's account (ROO-148).

    Deletion runs after `FellowshipRepositoryPort.lock_fellowship` on every Fellowship returned by
    `list_fellowship_ids`, so ownership and Group leadership read here cannot change underneath it.
    """

    async def list_fellowship_ids(self, end_user_id: UUID) -> list[UUID]:
        """Operating Fellowships where the End user holds an active membership."""
        ...

    async def lock_end_user(self, end_user_id: UUID) -> None:
        """Hold `app.user` until commit, so no new row can reference the End user during deletion."""
        ...

    async def list_owned_fellowships(self, end_user_id: UUID) -> list[OwnedFellowship]: ...

    async def list_groups_awaiting_leader(self, end_user_id: UUID) -> list[GroupAwaitingLeader]:
        """Operating Groups whose only Group Leader is this End user."""
        ...

    async def count_contributions(self, end_user_id: UUID) -> ContributionCounts: ...

    async def delete_personal_publications(self, end_user_id: UUID) -> None:
        """Delete every Post, Share, and Prayer request the End user wrote, with their responses."""
        ...

    async def delete_end_user(self, end_user_id: UUID) -> None:
        """Delete `app.user`; the schema cascades or nulls every row that points at it."""
        ...

    async def is_platform_admin(self, auth_user_id: UUID) -> bool:
        """Whether the credential is also an Admin User identity, which End-user deletion must keep."""
        ...

    async def delete_credential(self, auth_user_id: UUID) -> None: ...

    async def revoke_session_family(self, *, auth_user_id: UUID, family_id: UUID) -> None:
        """Revoke the refresh-token family the deletion request was signed in with."""
        ...
