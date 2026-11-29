"""Fellowship domain ports."""

from datetime import datetime
from typing import Optional, Protocol
from uuid import UUID

from portal.domain.fellowship.constants import ApplicationStatus, FellowshipRole
from portal.domain.fellowship.entities import (
    Fellowship,
    FellowshipApplication,
    FellowshipGroup,
    FellowshipInvitation,
    FellowshipMember,
    FellowshipMembership,
    FellowshipMembershipSummary,
)


class FellowshipRepositoryPort(Protocol):
    """Persistence for Fellowships and memberships."""

    async def insert_fellowship(self, payload: dict) -> None: ...

    async def get_by_id(self, fellowship_id: UUID) -> Optional[Fellowship]: ...

    async def insert_membership(self, payload: dict) -> None: ...

    async def get_membership(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMembership]: ...

    async def list_for_user(self, user_id: UUID) -> list[FellowshipMembershipSummary]: ...

    async def count_active_members(self, fellowship_id: UUID) -> int: ...

    async def admit_member_atomically(
        self, *, fellowship_id: UUID, user_id: UUID, role: str, max_active_members: int, covenant_accepted_at: Optional[datetime], membership_id: UUID
    ) -> bool:
        """Insert membership when under capacity. Returns False when full."""
        ...

    async def accept_covenant(self, *, fellowship_id: UUID, user_id: UUID, accepted_at: datetime) -> Optional[FellowshipMembership]: ...

    async def lock_fellowship(self, fellowship_id: UUID) -> bool:
        """Lock an active Fellowship row until the transaction ends. Returns False when it does not exist.

        Every admission mutation takes this lock first, so capacity, duplicate-membership, and
        application checks read committed state and cannot interleave.
        """
        ...


class FellowshipAdmissionRepositoryPort(Protocol):
    """Persistence for invitations, applications, and reentry restrictions."""

    async def insert_invitation(self, payload: dict) -> None: ...

    async def get_invitation(self, *, fellowship_id: UUID, invitation_id: UUID) -> Optional[FellowshipInvitation]: ...

    async def get_invitation_by_token(self, token: str) -> Optional[FellowshipInvitation]: ...

    async def list_invitations(self, fellowship_id: UUID) -> list[FellowshipInvitation]: ...

    async def revoke_invitation(self, *, invitation_id: UUID, revoked_at: datetime, revoked_by_user_id: UUID) -> None: ...

    async def insert_application(self, payload: dict) -> None: ...

    async def get_application(self, *, fellowship_id: UUID, application_id: UUID) -> Optional[FellowshipApplication]: ...

    async def get_pending_application(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipApplication]: ...

    async def list_applications(self, *, fellowship_id: UUID, status: Optional[ApplicationStatus]) -> list[FellowshipApplication]: ...

    async def decide_application(
        self, *, application_id: UUID, status: ApplicationStatus, decided_at: datetime, decided_by_user_id: Optional[UUID]
    ) -> None: ...

    async def has_active_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID) -> bool: ...


class FellowshipGroupRepositoryPort(Protocol):
    """Persistence for Groups, Group affiliation, and Fellowship roles.

    Mutations run after `FellowshipRepositoryPort.lock_fellowship`, so counts read here are
    serialized with every other membership change in the same Fellowship.
    """

    async def insert_group(self, payload: dict) -> None: ...

    async def get_group(self, *, fellowship_id: UUID, group_id: UUID) -> Optional[FellowshipGroup]: ...

    async def list_groups(self, fellowship_id: UUID) -> list[FellowshipGroup]: ...

    async def list_members(self, fellowship_id: UUID) -> list[FellowshipMember]: ...

    async def get_member(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMember]: ...

    async def count_group_members(self, group_id: UUID) -> int: ...

    async def count_group_leaders(self, group_id: UUID) -> int: ...

    async def update_member(self, *, membership_id: UUID, role: FellowshipRole, group_id: Optional[UUID]) -> None: ...


class FellowshipCapacitySettingsPort(Protocol):
    """Read Fellowship capacity from system settings."""

    async def get_max_active_members(self) -> int: ...

    async def get_max_group_members(self) -> int: ...


class PrimaryFellowshipStorePort(Protocol):
    """Account-synced Primary Fellowship preference."""

    async def get_primary_fellowship_id(self, user_id: UUID) -> Optional[UUID]: ...

    async def set_primary_fellowship_id(self, user_id: UUID, fellowship_id: Optional[UUID]) -> None: ...
