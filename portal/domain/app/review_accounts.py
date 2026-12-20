"""Store review provisioning identities and persistence contract."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


class ReviewConflict(Exception):
    """An existing account or Fellowship is unsafe to adopt."""


@dataclass(frozen=True)
class ReviewAccount:
    auth_id: UUID
    user_id: UUID
    fellowship_id: UUID


class ReviewSeedPort(Protocol):
    async def find(self, email: str, *, owner: bool) -> ReviewAccount | None: ...
    async def register(self, account: ReviewAccount, *, owner: bool) -> None: ...
    async def create_fellowship(self, owner: ReviewAccount, name: str) -> None: ...
    async def add_reviewer(self, reviewer: ReviewAccount) -> None: ...
    async def validate(self, owner: ReviewAccount, reviewer: ReviewAccount | None) -> None: ...
