"""PersonalPrayerRepository history, status, archive, ordering, owner isolation, and deletion cascades against PostgreSQL."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from portal.domain.journal.constants import PersonalPrayerFilter, PersonalPrayerStatus, PrayerEventKind, PrayerProgressKind
from portal.infrastructure.persistence.repositories.journal.personal_prayer_repository import PersonalPrayerRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import skip_unless_prayer_lifecycle


async def _insert_end_user(session: Session) -> UUID:
    auth_user_id = await session.fetchval(
        'INSERT INTO auth."user" (email, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', f"{uuid4()}@example.test"
    )
    return await session.fetchval('INSERT INTO app."user" (auth_user_id, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', auth_user_id)


async def _skip_if_tables_missing(session: Session) -> None:
    for table in ("journal.personal_prayers", "journal.personal_prayer_events"):
        if await session.fetchval("SELECT to_regclass($1)", table) is None:
            pytest.skip(f"{table} table is not migrated yet")
    await skip_unless_prayer_lifecycle(session)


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

    # Both prayers share one transaction timestamp; set known times so activity ordering is observable.
    base = datetime(2026, 9, 9, 12, 0, tzinfo=timezone.utc)
    await db_session.execute("UPDATE journal.personal_prayers SET created_at = $1 WHERE id = $2", base, active.id)
    await db_session.execute("UPDATE journal.personal_prayers SET created_at = $1 WHERE id = $2", base + timedelta(hours=1), quiet.id)
    await _set_event_created_at(db_session, older.id, base + timedelta(hours=2))
    await _set_event_created_at(db_session, newer.id, base + timedelta(hours=3))

    page0, total = await repository.list_for_user(user_id=alice_id, prayer_filter=PersonalPrayerFilter.ONGOING, page=0, page_size=1)
    page1, _ = await repository.list_for_user(user_id=alice_id, prayer_filter=PersonalPrayerFilter.ONGOING, page=1, page_size=1)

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
    assert await repository.list_for_user(user_id=bob_id, prayer_filter=PersonalPrayerFilter.ALL, page=0, page_size=20) == ([], 0)
    assert await repository.list_events_for_user(user_id=bob_id, prayer_id=prayer.id) == []
    assert await repository.add_followup_for_user(user_id=bob_id, prayer_id=prayer.id, event_date=date(2026, 9, 9), body="X") is None
    assert await repository.update_followup_for_user(user_id=bob_id, prayer_id=prayer.id, followup_id=followup.id, body="X") is None
    assert await repository.delete_followup_for_user(user_id=bob_id, prayer_id=prayer.id, followup_id=followup.id) is False

    assert await repository.lock_for_user(user_id=bob_id, prayer_id=prayer.id) is None
    assert (
        await repository.change_status_for_user(
            user_id=bob_id,
            prayer_id=prayer.id,
            from_status=PersonalPrayerStatus.ONGOING,
            to_status=PersonalPrayerStatus.ANSWERED,
            event_date=date(2026, 9, 9),
            body=None,
        )
        is None
    )
    assert await repository.archive_for_user(user_id=bob_id, prayer_id=prayer.id, event_date=date(2026, 9, 9)) is None
    assert await repository.restore_for_user(user_id=bob_id, prayer_id=prayer.id, event_date=date(2026, 9, 9)) is None
    assert await repository.delete_for_user(user_id=bob_id, prayer_id=prayer.id) is False
    assert await repository.get_for_user(user_id=alice_id, prayer_id=prayer.id) == prayer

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


@pytest.mark.asyncio
async def test_lifecycle_keeps_transitions_status_and_history_until_whole_deletion(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    prayer = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Family peace", body="Original prayer")
    other = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 8), title="Other", body="Stays")
    owned = {"user_id": alice_id, "prayer_id": prayer.id}
    followup = await repository.add_followup_for_user(**owned, event_date=date(2026, 9, 9), body="Update")
    assert followup is not None

    answer = {"from_status": PersonalPrayerStatus.ONGOING, "to_status": PersonalPrayerStatus.ANSWERED, "event_date": date(2026, 9, 10)}
    answered = await repository.change_status_for_user(**owned, **answer, body="Thanks")
    assert answered is not None and answered.status == PersonalPrayerStatus.ANSWERED
    assert await repository.change_status_for_user(**owned, **answer, body="Stale") is None

    archived = await repository.archive_for_user(**owned, event_date=date(2026, 9, 11))
    assert archived is not None and archived.is_archived and archived.status == PersonalPrayerStatus.ANSWERED
    assert await repository.archive_for_user(**owned, event_date=date(2026, 9, 11)) is None
    reopen = {"from_status": PersonalPrayerStatus.ANSWERED, "to_status": PersonalPrayerStatus.ONGOING, "event_date": date(2026, 9, 11)}
    assert await repository.change_status_for_user(**owned, **reopen, body=None) is None

    restored = await repository.restore_for_user(**owned, event_date=date(2026, 9, 12))
    assert restored is not None and not restored.is_archived and restored.status == PersonalPrayerStatus.ANSWERED
    assert await repository.restore_for_user(**owned, event_date=date(2026, 9, 12)) is None

    events = await repository.list_events_for_user(**owned)
    assert [event.kind for event in events] == [PrayerEventKind.RESTORE, PrayerEventKind.ARCHIVE, PrayerEventKind.STATUS_CHANGE, PrayerEventKind.FOLLOWUP]
    transition = events[2]
    assert (transition.from_status, transition.to_status, transition.body, transition.date) == (
        PersonalPrayerStatus.ONGOING,
        PersonalPrayerStatus.ANSWERED,
        "Thanks",
        date(2026, 9, 10),
    )
    for event in events[:3]:
        assert await repository.update_followup_for_user(**owned, followup_id=event.id, body="X") is None
        assert await repository.delete_followup_for_user(**owned, followup_id=event.id) is False
    assert await repository.delete_followup_for_user(**owned, followup_id=followup.id) is True
    assert await repository.list_events_for_user(**owned) == events[:3]

    assert await repository.delete_for_user(**owned) is True
    assert await repository.delete_for_user(**owned) is False
    assert await repository.get_for_user(**owned) is None
    assert await db_session.fetchval("SELECT count(*) FROM journal.personal_prayer_events WHERE prayer_id = $1", prayer.id) == 0
    assert await repository.get_for_user(user_id=alice_id, prayer_id=other.id) == other


@pytest.mark.asyncio
async def test_list_filters_by_status_and_archive_with_latest_activity_first(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    day = date(2026, 9, 8)
    ids = {}
    for title in ("ongoing", "answered", "released", "archived"):
        ids[title] = (await repository.create(user_id=alice_id, prayer_date=day, title=title, body="B")).id
    for title, status in (("released", "released"), ("answered", "answered"), ("archived", "answered")):
        await repository.change_status_for_user(
            user_id=alice_id, prayer_id=ids[title], from_status=PersonalPrayerStatus.ONGOING, to_status=PersonalPrayerStatus(status), event_date=day, body=None
        )
    await repository.archive_for_user(user_id=alice_id, prayer_id=ids["archived"], event_date=day)

    async def titles(prayer_filter: PersonalPrayerFilter) -> list[str]:
        items, total = await repository.list_for_user(user_id=alice_id, prayer_filter=prayer_filter, page=0, page_size=20)
        assert total == len(items)
        return [item.title for item in items]

    assert await titles(PersonalPrayerFilter.ONGOING) == ["ongoing"]
    assert await titles(PersonalPrayerFilter.ANSWERED) == ["answered"]
    assert await titles(PersonalPrayerFilter.RELEASED) == ["released"]
    assert await titles(PersonalPrayerFilter.ARCHIVED) == ["archived"]
    assert await titles(PersonalPrayerFilter.ALL) == ["answered", "released", "ongoing"]

    [archived], _ = await repository.list_for_user(user_id=alice_id, prayer_filter=PersonalPrayerFilter.ARCHIVED, page=0, page_size=20)
    assert archived.is_archived
    assert archived.followup_count == 0
    assert archived.latest_event is not None and archived.latest_event.kind == PrayerEventKind.ARCHIVE


@pytest.mark.asyncio
async def test_progress_in_range_has_creation_followups_and_transitions_even_when_archived(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    bob_id = await _insert_end_user(db_session)
    first_day, last_day = date(2026, 9, 6), date(2026, 9, 12)

    prayer = await repository.create(user_id=alice_id, prayer_date=first_day, title="Family peace", body="Original")
    # One test transaction shares now(); put the creation before its events, as separate requests would.
    await db_session.execute("UPDATE journal.personal_prayers SET created_at = created_at - interval '1 hour' WHERE id = $1", prayer.id)
    earlier = await repository.create(user_id=alice_id, prayer_date=first_day - timedelta(days=1), title="Earlier", body="Before the range")
    followup = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 8), body="We talked")
    await repository.change_status_for_user(
        user_id=alice_id, prayer_id=prayer.id, from_status=PersonalPrayerStatus.ONGOING, to_status=PersonalPrayerStatus.ANSWERED, event_date=last_day, body=None
    )
    late = await repository.add_followup_for_user(user_id=alice_id, prayer_id=earlier.id, event_date=last_day + timedelta(days=1), body="After the range")
    await repository.archive_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=last_day)
    await repository.restore_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=last_day)
    await repository.archive_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=last_day)
    await repository.create(user_id=bob_id, prayer_date=first_day, title="Bob", body="Private")
    assert followup is not None and late is not None

    progress = await repository.list_progress_for_user(user_id=alice_id, from_date=first_day, to_date=last_day)

    assert [(item.kind, item.date, item.body, item.prayer_id, item.prayer_title) for item in progress] == [
        (PrayerProgressKind.STATUS_CHANGE, last_day, None, prayer.id, "Family peace"),
        (PrayerProgressKind.FOLLOWUP, date(2026, 9, 8), "We talked", prayer.id, "Family peace"),
        (PrayerProgressKind.CREATED, first_day, "Original", prayer.id, "Family peace"),
    ]
    transition, update, created = progress
    assert (transition.from_status, transition.to_status) == (PersonalPrayerStatus.ONGOING, PersonalPrayerStatus.ANSWERED)
    assert (update.id, update.created_at, update.from_status, update.to_status) == (followup.id, followup.created_at, None, None)
    # The original never changes, so later prayer activity must not look like an edit of it.
    assert (created.id, created.updated_at) == (prayer.id, created.created_at)


@pytest.mark.asyncio
async def test_progress_follows_write_order_and_reflects_followup_edits_and_deletions(db_session) -> None:
    await _skip_if_tables_missing(db_session)
    repository = PersonalPrayerRepository(db_session)
    alice_id = await _insert_end_user(db_session)
    prayer = await repository.create(user_id=alice_id, prayer_date=date(2026, 9, 1), title="Trip", body="Original")
    # Flying west: the second followup is written later but on an earlier local date.
    first = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 10), body="Taipei")
    second = await repository.add_followup_for_user(user_id=alice_id, prayer_id=prayer.id, event_date=date(2026, 9, 9), body="Toronto")
    assert first is not None and second is not None
    period = {"user_id": alice_id, "from_date": date(2026, 9, 6), "to_date": date(2026, 9, 12)}

    assert [item.id for item in await repository.list_progress_for_user(**period)] == [second.id, first.id]

    await repository.update_followup_for_user(user_id=alice_id, prayer_id=prayer.id, followup_id=first.id, body="Taipei, corrected")
    await repository.delete_followup_for_user(user_id=alice_id, prayer_id=prayer.id, followup_id=second.id)
    assert [(item.id, item.body) for item in await repository.list_progress_for_user(**period)] == [(first.id, "Taipei, corrected")]

    await repository.delete_for_user(user_id=alice_id, prayer_id=prayer.id)
    assert await repository.list_progress_for_user(**period) == []
