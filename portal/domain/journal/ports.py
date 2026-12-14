"""Repository ports for Private Journal."""

from datetime import date
from typing import Protocol
from uuid import UUID

from portal.domain.journal.entities import DiaryEntry


class DiaryRepositoryPort(Protocol):
    async def create(self, *, user_id: UUID, entry_date: date, title: str, body: str) -> DiaryEntry: ...

    async def get_for_user(self, *, user_id: UUID, diary_id: UUID) -> DiaryEntry | None: ...

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[DiaryEntry], int]: ...

    async def update_for_user(self, *, user_id: UUID, diary_id: UUID, title: str, body: str, entry_date: date) -> DiaryEntry | None: ...

    async def delete_for_user(self, *, user_id: UUID, diary_id: UUID) -> bool: ...
