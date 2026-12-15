"""PersonalPrayerRepository history, ordering, owner isolation, and account-deletion cascade against PostgreSQL."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.domain.journal.constants import PersonalPrayerStatus, PrayerEventKind
from portal.infrastructure.persistence.repositories.journal.personal_prayer_repository import PersonalPrayerRepository
from portal.libs.database import Session


async def _insert_end_user(session: Session) -> UUID:
    auth_user_id = await session.fetchval(
        'INSERT INTO auth."user" (email, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', f"{uuid4()}@example.test"
    )
    return await session.fetchval('INSERT INTO app."user" (auth_user_id, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', auth_user_id)


async def _skip_if_tables_missing(session: Session) -> None:
    for table in ("journal.personal_prayers", "journal.personal_prayer_events"):
        if await session.fetchval("SELECT to_regclass($1)", table) is None:
            pytest.skip(f"{table} table is not migrated yet")


async def _set_event_created_at(session: Session, event_id: UUID, created_at: datetime) -> None:
    await session.execute("UPDATE journal.personal_prayer_events SET created_at = $1 WHERE id = $2", created_at, event_id)


@pytest.mark.asyncio
async def test_followups_build_descending_history_and_edit_or_delete_only_the_selected_one(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)

    prayer = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Family peace", body="Original prayer")
    assert prayer.status == PersonalPrayerStatus.ONGOING
    assert prayer.date == date(2026, 9, 8)

    first = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 9), body="First update")
    second = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 10), body="Second update")
    assert first is not None and second is not None
    assert first.kind == PrayerEventKind.FOLLOWUP

    events = await repository.list_events_for_user(user_id=alice_id, prayer_id=prayer.id)
    assert [event.id for event in events] == [second.id, first.id]

    edited = await repository.update_followup_for_user(user_id=alice_id, prayer_id=prayer.id, followup_id=second.id, body="Corrected")
    assert edited is not None
    assert (edited.id, edited.body, edited.date, edited.created_at) == (second.id, "Corrected", second.date, second.created_at)

    assert await repository.delete_followup_for_user(user_id=alice_id, prayer_id=prayer.id, followup_id=second.id) is True
    assert await repository.delete_followup_for_user(user_id=alice_id, prayer_id=prayer.id, followup_id=second.id) is False

    assert await repository.get_for_user(user_id=alice_id, prayer_id=prayer.id) == prayer
    assert [(event.id, event.body) for event in await repository.list_events_for_user(user_id=alice_id, prayer_id=prayer.id)] == [(first.id, "First update")]


@pytest.mark.asyncio
async def test_list_orders_by_latest_activity_and_carries_count_and_latest_event(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)

    quiet = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Quiet", body="A")
    active = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Active", body="B")
    older = await repository.add_followup_for_user(user_id=alice_id, prayer_id=active.id, event_date=date(2026, 9, 9), body="Older")
    newer = await repository.add_followup_for_user(user_id=alice_id, prayer_id=active.id, event_date=date(2026, 9, 10), body="Newer")
    assert older is not None and newer is not None

    # All rows share one transaction timestamp; spread them out so activity ordering is observable.
    base = datetime(2026, 9, 9, 12, 0, tzinfo=timezone.utc)
    await db_session.execute("UPDATE journal.personal_prayers SET created_at = $1 WHERE id = $2", base, active.id)
    await db_session.execute("UPDATE journal.personal_prayers SET created_at = $1 WHERE id = $2", base + timedelta(hours=1), quiet.id)
    await _set_event_created_at(db_session, older.id, base + timedelta(hours=2))
    await _set_event_created_at(db_session, newer.id, base + timedelta(hours=3))

    page0, total = await repository.list_for_user(user_id=alice_id, page=0, page_size=1)
    page1, _ = await repository.list_for_user(user_id=alice_id, page=1, page_size=1)

    assert total == 2
    [first] = page0
    assert first.id == active.id
    assert first.followup_count == 2
    assert first.last_activity_at == base + timedelta(hours=3)
    assert first.latest_event is not None and first.latest_event.id == newer.id
    [second] = page1
    assert second.id == quiet.id
    assert second.followup_count == 0
    assert second.latest_event is None
    assert second.last_activity_at == base + timedelta(hours=1)


@pytest.mark.asyncio
async def test_another_end_user_cannot_reach_a_prayer_or_its_followups(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    bob_id = await _insert_end_user(db_session)

    prayer = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Alice", body="Private")
    followup = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 9), body="Mine")
    assert followup is not None

    assert await repository.get_for_user(user_id=bob_id, prayer_id=prayer.id) is None
    assert await repository.list_for_user(user_id=bob_id, page=0, page_size=20) == ([], 0)
    assert await repository.list_events_for_user(user_id=bob_id, prayer_id=prayer.id) == []
    assert await repository.add_followup_for_user(user_id=bob_id, prayer_id=prayer.id, event_date=date(2026, 9, 9), body="X") is None
    assert await repository.update_followup_for_user(user_id=bob_id, prayer_id=prayer.id, followup_id=followup.id, body="X") is None
    assert await repository.delete_followup_for_user(user_id=bob_id, prayer_id=prayer.id, followup_id=followup.id) is False

    other = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Other", body="Other")
    assert await repository.update_followup_for_user(user_id=alice_id, prayer_id=other.id, followup_id=followup.id, body="X") is None

    [kept] = await repository.list_events_for_user(user_id=alice_id, prayer_id=prayer.id)
    assert kept.body == "Mine"


@pytest.mark.asyncio
async def test_prayers_and_followups_cascade_on_end_user_deletion(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    bob_id = await _insert_end_user(db_session)

    alice_prayer = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Alice", body="Private")
    await repository.add_followup_for_user(user_id=alice_id, prayer_id=alice_prayer.id, event_date=date(2026, 9, 9), body="Update")
    bob_prayer = await repository.create(user_id=bob_id, prayer_date=date(2026, 9, 8), title="Bob", body="Stays")

    await db_session.execute('DELETE FROM app."user" WHERE id = $1', alice_id)

    assert await db_session.fetchval("SELECT count(*) FROM journal.personal_prayers WHERE id = $1", alice_prayer.id) == 0
    assert await db_session.fetchval("SELECT count(*) FROM journal.personal_prayer_events WHERE prayer_id = $1", alice_prayer.id) == 0
    assert await repository.get_for_user(user_id=bob_id, prayer_id=bob_prayer.id) == bob_prayer
