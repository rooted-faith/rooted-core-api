"""PostgreSQL persistence for private Diary entries (ROO-241)."""

from datetime import date
from uuid import UUID, uuid7

import sqlalchemy as sa

from portal.domain.journal.entities import DiaryEntry
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models.journal import Diary


class DiaryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _select_diary(self):
        return self._session.select(Diary.id, Diary.user_id, Diary.date, Diary.title, Diary.body, Diary.created_at, Diary.updated_at)

    async def create(self, *, user_id: UUID, entry_date: date, title: str, body: str) -> DiaryEntry:
        diary_id = uuid7()
        await self._session.insert(Diary).values(id=diary_id, user_id=user_id, date=entry_date, title=title, body=body).execute()
        saved = await self.get_for_user(user_id=user_id, diary_id=diary_id)
        if saved is None:
            raise RuntimeError(f"Inserted diary id={diary_id} for user={user_id} could not be read back")
        return saved

    async def get_for_user(self, *, user_id: UUID, diary_id: UUID) -> DiaryEntry | None:
        return await self._select_diary().where(Diary.id == diary_id).where(Diary.user_id == user_id).fetchrow(as_model=DiaryEntry)

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[DiaryEntry], int]:
        items, total = await (
            self._select_diary()
            .where(Diary.user_id == user_id)
            .order_by([Diary.date.desc(), Diary.created_at.desc(), Diary.id.desc()])
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(no_order_by=False, as_model=DiaryEntry)
        )
        return items or [], int(total or 0)

    async def update_for_user(self, *, user_id: UUID, diary_id: UUID, title: str, body: str, entry_date: date) -> DiaryEntry | None:
        result = await (
            self._session.update(Diary)
            .values(title=title, body=body, date=entry_date, updated_at=sa.func.now())
            .where(Diary.id == diary_id)
            .where(Diary.user_id == user_id)
            .execute()
        )
        if affected_rows(result) < 1:
            return None
        return await self.get_for_user(user_id=user_id, diary_id=diary_id)

    async def delete_for_user(self, *, user_id: UUID, diary_id: UUID) -> bool:
        result = await self._session.delete(Diary).where(Diary.id == diary_id).where(Diary.user_id == user_id).execute()
        return affected_rows(result) > 0
