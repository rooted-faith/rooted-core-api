"""DiaryRepository CRUD, ordering, owner-isolation, and account-deletion cascade tests against PostgreSQL."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.infrastructure.persistence.repositories.journal.diary_repository import DiaryRepository
from portal.libs.database import Session


async def _insert_end_user(session: Session) -> tuple[UUID, UUID]:
    auth_user_id = await session.fetchval(
        'INSERT INTO auth."user" (email, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', f"{uuid4()}@example.test"
    )
    end_user_id = await session.fetchval(
        'INSERT INTO app."user" (auth_user_id, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', auth_user_id
    )
    return auth_user_id, end_user_id


async def _skip_if_table_missing(session: Session) -> None:
    exists = await session.fetchval("SELECT to_regclass('journal.diaries')")
    if exists is None:
        pytest.skip("journal.diaries table is not migrated yet")


@pytest.mark.asyncio
async def test_diary_crud_keeps_record_date_and_created_at_separate_from_updated_at(db_session) -> None:
    await _skip_if_table_missing(db_session)
    repository = DiaryRepository(db_session)
    _, alice_id = await _insert_end_user(db_session)

    created = await repository.create(user_id=alice_id, entry_date=date(2026, 9, 8), title="Yesterday", body="First draft")
    assert created.user_id == alice_id
    assert created.date == date(2026, 9, 8)
    assert created.title == "Yesterday"
    assert created.body == "First draft"

    fetched = await repository.get_for_user(user_id=alice_id, diary_id=created.id)
    assert fetched == created

    updated = await repository.update_for_user(
        user_id=alice_id, diary_id=created.id, title="Yesterday revised", body="Updated body", entry_date=date(2026, 9, 8)
    )
    assert updated is not None
    assert updated.id == created.id
    assert updated.date == date(2026, 9, 8)
    assert updated.title == "Yesterday revised"
    assert updated.body == "Updated body"
    assert updated.created_at == created.created_at
    assert updated.updated_at >= created.updated_at

    assert await repository.delete_for_user(user_id=alice_id, diary_id=created.id) is True
    assert await repository.get_for_user(user_id=alice_id, diary_id=created.id) is None
    assert await repository.delete_for_user(user_id=alice_id, diary_id=created.id) is False


@pytest.mark.asyncio
async def test_diary_list_orders_by_date_desc_then_created_at_desc_and_isolates_users(db_session) -> None:
    await _skip_if_table_missing(db_session)
    repository = DiaryRepository(db_session)
    _, alice_id = await _insert_end_user(db_session)
    _, bob_id = await _insert_end_user(db_session)

    early = await repository.create(user_id=alice_id, entry_date=date(2026, 9, 8), title="Sept 8 early", body="A")
    newest_day = await repository.create(user_id=alice_id, entry_date=date(2026, 9, 9), title="Sept 9", body="B")
    later_same_day = await repository.create(user_id=alice_id, entry_date=date(2026, 9, 8), title="Sept 8 later", body="C")
    await repository.create(user_id=bob_id, entry_date=date(2026, 9, 10), title="Bob entry", body="Private")

    # Separate created_at timestamps explicitly inside the same transaction.
    base_time = datetime(2026, 9, 9, 12, 0, tzinfo=timezone.utc)
    await db_session.execute("UPDATE journal.diaries SET created_at = $1 WHERE id = $2", base_time, early.id)
    await db_session.execute("UPDATE journal.diaries SET created_at = $1 WHERE id = $2", base_time + timedelta(minutes=5), later_same_day.id)

    page0, total0 = await repository.list_for_user(user_id=alice_id, page=0, page_size=2)
    page1, total1 = await repository.list_for_user(user_id=alice_id, page=1, page_size=2)

    assert total0 == 3
    assert total1 == 3
    assert [entry.id for entry in page0] == [newest_day.id, later_same_day.id]
    assert [entry.id for entry in page1] == [early.id]

    assert await repository.get_for_user(user_id=bob_id, diary_id=early.id) is None
    assert await repository.update_for_user(user_id=bob_id, diary_id=early.id, title="X", body="Y", entry_date=date(2026, 9, 8)) is None
    assert await repository.delete_for_user(user_id=bob_id, diary_id=early.id) is False


@pytest.mark.asyncio
async def test_diary_cascades_on_end_user_deletion(db_session) -> None:
    await _skip_if_table_missing(db_session)
    repository = DiaryRepository(db_session)
    _, alice_id = await _insert_end_user(db_session)
    _, bob_id = await _insert_end_user(db_session)

    alice_diary = await repository.create(user_id=alice_id, entry_date=date(2026, 9, 8), title="Alice", body="Private")
    bob_diary = await repository.create(user_id=bob_id, entry_date=date(2026, 9, 8), title="Bob", body="Stays")

    await db_session.execute('DELETE FROM app."user" WHERE id = $1', alice_id)

    assert await repository.get_for_user(user_id=alice_id, diary_id=alice_diary.id) is None
    assert await repository.get_for_user(user_id=bob_id, diary_id=bob_diary.id) == bob_diary
