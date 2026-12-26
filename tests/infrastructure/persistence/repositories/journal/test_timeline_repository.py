"""JournalTimelineRepository filters, ordering, pagination, calendar dates, and owner isolation against PostgreSQL."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4, uuid7

import pytest

from portal.domain.devotion.constants import DevotionStatus
from portal.domain.journal.constants import JournalSource
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.infrastructure.persistence.repositories.journal.diary_repository import DiaryRepository
from portal.infrastructure.persistence.repositories.journal.timeline_repository import JournalTimelineRepository
from portal.libs.database import Session
from portal.models import BibleBook, BibleVersion, LessonNote
from portal.models.journal import Diary
from tests.infrastructure.persistence.db import skip_unless_reflection_questions

DAY_1 = date(2198, 3, 1)
DAY_2 = date(2198, 3, 2)
DAY_3 = date(2198, 3, 3)
PROMPTS = ["What is God saying?", "How will you respond?"]
# Locale code whose language matches only the Bible version these tests insert.
LOCALE_CODE = "zz"


def _at(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


async def _insert_end_user(session: Session) -> UUID:
    auth_user_id = await session.fetchval(
        'INSERT INTO auth."user" (email, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', f"{uuid4()}@example.test"
    )
    return await session.fetchval('INSERT INTO app."user" (auth_user_id, created_by, updated_by) VALUES ($1, \'test\', \'test\') RETURNING id', auth_user_id)


async def _skip_if_table_missing(session: Session) -> None:
    if await session.fetchval("SELECT to_regclass('journal.diaries')") is None:
        pytest.skip("journal.diaries table is not migrated yet")
    await skip_unless_reflection_questions(session)


async def _insert_diary(session: Session, user_id: UUID, day: date, title: str, body: str, created_at: datetime) -> UUID:
    diary_id = uuid7()
    await session.insert(Diary).values(id=diary_id, user_id=user_id, date=day, title=title, body=body, created_at=created_at, updated_at=created_at).execute()
    return diary_id


async def _insert_response(session: Session, user_id: UUID, day: date, reflects: list[str], body: str | None, created_at: datetime) -> UUID:
    note_id = uuid7()
    await (
        session.insert(LessonNote)
        .values(id=note_id, user_id=user_id, date=day, body=body, reflect_answers=reflects, created_at=created_at, updated_at=created_at)
        .execute()
    )
    return note_id


async def _schedule_lesson(session: Session, day: date) -> UUID:
    """Schedule a ready John 3:16–3:18 lesson on `day` with an `en` translation and a `zz` Bible titled 'Johannes'."""
    devotion_repository = DevotionRepository(session)
    locale = await devotion_repository.resolve_locale("en")
    if locale is None:
        pytest.skip("Locale 'en' is not seeded")
    devotion_id = uuid4()
    await devotion_repository.insert_devotion(devotion_id, "JHN.3.16", "JHN.3.18")
    await devotion_repository.upsert_translation(devotion_id, locale.id, PROMPTS, "Apply", "Pray")
    await devotion_repository.update_devotion_status(devotion_id, DevotionStatus.READY)
    await devotion_repository.insert_daily_lesson_schedule(day, devotion_id)

    version_id = uuid4()
    await (
        session.insert(BibleVersion)
        .values(
            id=version_id,
            youversion_bible_id=f"zz-{uuid4().hex[:12]}",
            abbreviation="ZZ",
            title="Test",
            localized_title="Test",
            language_tag=LOCALE_CODE,
            is_active=True,
        )
        .execute()
    )
    await (
        session.insert(BibleBook)
        .values(bible_version_id=version_id, book_code="JHN", title="Johannes", canon="new_testament", sequence=43.0, chapter_count=21)
        .execute()
    )
    return locale.id


class _Seed:
    def __init__(self) -> None:
        self.alice: UUID
        self.bob: UUID
        self.locale_id: UUID
        self.ids: dict[str, UUID] = {}


async def _seed(session: Session) -> _Seed:
    await _skip_if_table_missing(session)
    seed = _Seed()
    seed.alice = await _insert_end_user(session)
    seed.bob = await _insert_end_user(session)
    seed.locale_id = await _schedule_lesson(session, DAY_2)
    seed.ids["diary_day1"] = await _insert_diary(session, seed.alice, DAY_1, "Morning", "Rain on the roof", _at(DAY_1, 7))
    seed.ids["response_day1"] = await _insert_response(session, seed.alice, DAY_1, ["Be still"], "Quiet heart", _at(DAY_1, 8))
    seed.ids["response_day2"] = await _insert_response(session, seed.alice, DAY_2, ["I will listen", "Call my sister"], None, _at(DAY_2, 6))
    seed.ids["diary_day2_listen"] = await _insert_diary(session, seed.alice, DAY_2, "Listen", "Learning to listen", _at(DAY_2, 9))
    seed.ids["diary_day2_late"] = await _insert_diary(session, seed.alice, DAY_2, "Evening", "100% grateful", _at(DAY_2, 21))
    # Written on DAY_3 about DAY_1: created last, but its record date keeps it on DAY_1.
    seed.ids["diary_day1_backdated"] = await _insert_diary(session, seed.alice, DAY_1, "Remembering", "Looking back", _at(DAY_3, 10))
    seed.ids["bob_diary"] = await _insert_diary(session, seed.bob, DAY_2, "Listen too", "Bob listens", _at(DAY_2, 10))
    seed.ids["bob_response"] = await _insert_response(session, seed.bob, DAY_2, ["listen"], "Bob note", _at(DAY_2, 11))
    return seed


async def _list(repository: JournalTimelineRepository, seed: _Seed, **filters):
    params = {"source": None, "record_date": None, "text": None, "locale_id": seed.locale_id, "locale_code": LOCALE_CODE, "page": 0, "page_size": 100}
    params.update(filters)
    return await repository.list_for_user(user_id=params.pop("user_id", seed.alice), **params)


@pytest.mark.asyncio
async def test_timeline_mixes_sources_newest_record_date_first_then_creation_time(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    records, total = await _list(repository, seed)

    assert total == 6
    assert [record.id for record in records] == [
        seed.ids["diary_day2_late"],
        seed.ids["diary_day2_listen"],
        seed.ids["response_day2"],
        seed.ids["diary_day1_backdated"],
        seed.ids["response_day1"],
        seed.ids["diary_day1"],
    ]
    assert {record.source for record in records} == {JournalSource.DIARY, JournalSource.DEVOTION}


@pytest.mark.asyncio
async def test_response_records_carry_canonical_content_and_lesson_context(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    records, _ = await _list(repository, seed)
    by_id = {record.id: record for record in records}

    scheduled = by_id[seed.ids["response_day2"]]
    assert scheduled.source == JournalSource.DEVOTION
    assert scheduled.title is None
    assert scheduled.body is None
    assert scheduled.reflects == ["I will listen", "Call my sister"]
    assert scheduled.reflect_prompts == PROMPTS
    assert scheduled.passage is not None
    assert (scheduled.passage.start, scheduled.passage.end, scheduled.passage.ref) == ("JHN.3.16", "JHN.3.18", "Johannes 3:16–3:18")
    assert scheduled.created_at == _at(DAY_2, 6)

    unscheduled = by_id[seed.ids["response_day1"]]
    assert unscheduled.passage is None
    assert unscheduled.reflect_prompts is None
    assert unscheduled.body == "Quiet heart"

    diary = by_id[seed.ids["diary_day2_listen"]]
    assert (diary.source, diary.title, diary.body, diary.reflects, diary.passage) == (JournalSource.DIARY, "Listen", "Learning to listen", None, None)


@pytest.mark.asyncio
async def test_passage_ref_is_absent_without_a_matching_locale_but_the_address_remains(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    records, _ = await _list(repository, seed, locale_id=None, locale_code=None, source=JournalSource.DEVOTION, record_date=DAY_2)

    assert len(records) == 1
    assert records[0].passage is not None
    assert (records[0].passage.start, records[0].passage.ref) == ("JHN.3.16", None)
    assert records[0].reflect_prompts is None


@pytest.mark.asyncio
async def test_source_date_and_text_filters_combine(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    records, total = await _list(repository, seed, text="listen", source=JournalSource.DIARY, record_date=DAY_2)
    assert (total, [record.id for record in records]) == (1, [seed.ids["diary_day2_listen"]])

    records, _ = await _list(repository, seed, text="LISTEN")
    assert [record.id for record in records] == [seed.ids["diary_day2_listen"], seed.ids["response_day2"]]

    records, _ = await _list(repository, seed, text="listen", source=JournalSource.DEVOTION)
    assert [record.id for record in records] == [seed.ids["response_day2"]]

    records, _ = await _list(repository, seed, text="listen", record_date=DAY_1)
    assert (records, _) == ([], 0)


@pytest.mark.asyncio
async def test_text_search_covers_diary_title_body_response_answers_notes_and_passage_ref(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    async def ids_for(text: str) -> set[UUID]:
        records, _ = await _list(repository, seed, text=text)
        return {record.id for record in records}

    assert await ids_for("morning") == {seed.ids["diary_day1"]}
    assert await ids_for("roof") == {seed.ids["diary_day1"]}
    assert await ids_for("my sister") == {seed.ids["response_day2"]}
    assert await ids_for("quiet") == {seed.ids["response_day1"]}
    assert await ids_for("johannes 3:16") == {seed.ids["response_day2"]}
    assert await ids_for("100%") == {seed.ids["diary_day2_late"]}
    assert await ids_for("_") == set()
    # JSON punctuation inside the stored answer array is not searchable text.
    assert await ids_for('", "') == set()


@pytest.mark.asyncio
async def test_pages_cover_every_record_exactly_once(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    everything, _ = await _list(repository, seed)

    collected: list[UUID] = []
    for page in range(3):
        records, total = await _list(repository, seed, page=page, page_size=2)
        assert total == 6
        collected.extend(record.id for record in records)

    assert collected == [record.id for record in everything]
    beyond, total = await _list(repository, seed, page=3, page_size=2)
    assert (beyond, total) == ([], 6)


@pytest.mark.asyncio
async def test_records_are_isolated_between_users(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    bob_records, bob_total = await _list(repository, seed, user_id=seed.bob)
    assert bob_total == 2
    assert {record.id for record in bob_records} == {seed.ids["bob_diary"], seed.ids["bob_response"]}

    alice_listen, _ = await _list(repository, seed, text="listen")
    assert seed.ids["bob_diary"] not in {record.id for record in alice_listen}

    common = {"locale_id": seed.locale_id, "locale_code": LOCALE_CODE}
    assert await repository.get_for_user(user_id=seed.alice, source=JournalSource.DIARY, record_id=seed.ids["bob_diary"], **common) is None
    assert await repository.get_for_user(user_id=seed.alice, source=JournalSource.DEVOTION, record_id=seed.ids["bob_response"], **common) is None


@pytest.mark.asyncio
async def test_get_for_user_reads_one_record_by_source_and_id(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    common = {"user_id": seed.alice, "locale_id": seed.locale_id, "locale_code": LOCALE_CODE}

    response = await repository.get_for_user(source=JournalSource.DEVOTION, record_id=seed.ids["response_day2"], **common)
    assert response is not None
    assert response.passage is not None and response.passage.ref == "Johannes 3:16–3:18"
    assert response.reflects == ["I will listen", "Call my sister"]

    diary = await repository.get_for_user(source=JournalSource.DIARY, record_id=seed.ids["diary_day1"], **common)
    assert diary is not None and diary.title == "Morning"

    assert await repository.get_for_user(source=JournalSource.DIARY, record_id=seed.ids["response_day2"], **common) is None


@pytest.mark.asyncio
async def test_record_dates_mark_days_with_records_in_range_per_user_and_source(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)

    assert await repository.list_record_dates(user_id=seed.alice, from_date=DAY_1, to_date=DAY_3, source=None) == [DAY_1, DAY_2]
    assert await repository.list_record_dates(user_id=seed.alice, from_date=DAY_2, to_date=DAY_3, source=None) == [DAY_2]
    assert await repository.list_record_dates(user_id=seed.alice, from_date=DAY_1, to_date=DAY_3, source=JournalSource.DEVOTION) == [DAY_1, DAY_2]
    assert await repository.list_record_dates(user_id=seed.bob, from_date=DAY_1, to_date=DAY_3, source=JournalSource.DIARY) == [DAY_2]
    assert await repository.list_record_dates(user_id=seed.bob, from_date=DAY_3, to_date=DAY_3 + timedelta(days=30), source=None) == []


@pytest.mark.asyncio
async def test_diary_edits_and_deletion_flow_through_to_timeline_and_dates(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    diaries = DiaryRepository(db_session)

    await diaries.update_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day1"], title="Morning", body="Edited later", entry_date=DAY_1)
    records, _ = await _list(repository, seed)
    assert records[-1].id == seed.ids["diary_day1"]
    assert records[-1].date == DAY_1
    assert records[-1].body == "Edited later"

    await diaries.update_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day2_late"], title="Evening", body="100% grateful", entry_date=DAY_3)
    records, _ = await _list(repository, seed)
    assert (records[0].id, records[0].date) == (seed.ids["diary_day2_late"], DAY_3)
    assert await repository.list_record_dates(user_id=seed.alice, from_date=DAY_3, to_date=DAY_3, source=None) == [DAY_3]

    await diaries.delete_for_user(user_id=seed.alice, diary_id=seed.ids["diary_day2_late"])
    records, total = await _list(repository, seed)
    assert total == 5
    assert seed.ids["diary_day2_late"] not in {record.id for record in records}
    assert await repository.list_record_dates(user_id=seed.alice, from_date=DAY_3, to_date=DAY_3, source=None) == []


@pytest.mark.asyncio
async def test_response_saved_through_today_appears_in_timeline_as_the_same_record(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    devotion_repository = DevotionRepository(db_session)

    saved = await devotion_repository.upsert_lesson_note(seed.bob, DAY_3, "First save", ["Answer"], [])
    resaved = await devotion_repository.upsert_lesson_note(seed.bob, DAY_3, "Second save", ["Answer"], [])

    records, _ = await _list(repository, seed, user_id=seed.bob, record_date=DAY_3)
    assert [record.id for record in records] == [saved.id] == [resaved.id]
    assert records[0].body == "Second save"


@pytest.mark.asyncio
async def test_records_created_at_the_same_instant_on_one_day_fall_back_to_id_order(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    same_instant = _at(DAY_3, 12)
    first = await _insert_diary(db_session, seed.bob, DAY_3, "First", "Same instant", same_instant)
    second = await _insert_diary(db_session, seed.bob, DAY_3, "Second", "Same instant", same_instant)

    pages = [await _list(repository, seed, user_id=seed.bob, record_date=DAY_3, page=page, page_size=1) for page in range(2)]

    assert [records[0].id for records, _ in pages] == sorted([first, second], reverse=True)


@pytest.mark.asyncio
async def test_range_read_returns_every_owned_record_inside_inclusive_bounds_in_timeline_order(db_session) -> None:
    seed = await _seed(db_session)
    repository = JournalTimelineRepository(db_session)
    common = {"locale_id": seed.locale_id, "locale_code": LOCALE_CODE}

    everything, _ = await _list(repository, seed)
    assert await repository.list_for_user_in_range(user_id=seed.alice, from_date=DAY_1, to_date=DAY_2, **common) == everything

    # Written on DAY_3 about DAY_1: record dates decide membership.
    assert await repository.list_for_user_in_range(user_id=seed.alice, from_date=DAY_3, to_date=DAY_3, **common) == []
    day_1 = await repository.list_for_user_in_range(user_id=seed.alice, from_date=DAY_1, to_date=DAY_1, **common)
    assert [record.id for record in day_1] == [seed.ids["diary_day1_backdated"], seed.ids["response_day1"], seed.ids["diary_day1"]]
