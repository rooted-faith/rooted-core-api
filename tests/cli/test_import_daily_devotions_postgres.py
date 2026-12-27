"""The import-daily-devotions command against real PostgreSQL, read back through the Devotion service (ROO-455)."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from portal.application.devotion.commands import DailyLessonScheduleQuery
from portal.application.devotion.devotion_service import DevotionService
from portal.application.devotion.results import DevotionDetailResult
from portal.cli import import_daily_devotions
from portal.domain.devotion.constants import DevotionStatus
from portal.domain.devotion.publication import find_publication_gaps
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.database import Session
from tests.cli.test_import_daily_devotions import LOCALE_SUFFIXES, csv_row, run, write_csv
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_reflection_questions

TODAY = date(2193, 6, 1)
LAST_DAY = TODAY + timedelta(days=30)


def in_database[T](work: Callable[[Session], Awaitable[T]]) -> T:
    async def _run() -> T:
        session = await open_session_or_skip()
        try:
            result = await work(session)
            await session.commit()
            return result
        finally:
            await session.close()

    return asyncio.run(_run())


async def _clean(session: Session) -> None:
    devotion_ids = await session.fetchval("SELECT array_agg(devotion_id) FROM devotion.daily_lesson_schedule WHERE date BETWEEN $1 AND $2", TODAY, LAST_DAY)
    await session.execute("DELETE FROM devotion.daily_lesson_schedule WHERE date BETWEEN $1 AND $2", TODAY, LAST_DAY)
    await session.execute("DELETE FROM devotion.devotions WHERE id = ANY($1::uuid[])", devotion_ids or [])


async def _check_database(session: Session) -> None:
    await skip_unless_reflection_questions(session)
    if {import_daily_devotions.locale_column_suffix(locale.code) for locale in await DevotionRepository(session).list_active_locales()} != set(LOCALE_SUFFIXES):
        pytest.skip("The three launch locales are not seeded")
    await _clean(session)


@pytest.fixture(autouse=True)
def launch_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    in_database(_check_database)
    monkeypatch.setattr(import_daily_devotions, "utc_today", lambda: TODAY)
    yield
    in_database(_clean)


def read_lessons() -> dict[date, DevotionDetailResult]:
    async def _read(session: Session) -> dict[date, DevotionDetailResult]:
        service = DevotionService(DevotionRepository(session), None, now_provider=lambda: datetime(2193, 6, 1, 12, tzinfo=timezone.utc))
        schedule = await service.get_daily_lesson_schedule(DailyLessonScheduleQuery(from_date=TODAY, to_date=LAST_DAY))
        return {item.date: await service.get_devotion(item.devotion_id) for item in schedule.items if item.devotion_id}

    return in_database(_read)


def schedule_existing(lesson_date: date) -> UUID:
    async def _write(session: Session) -> UUID:
        repository = DevotionRepository(session)
        devotion_id = uuid4()
        await repository.insert_devotion(devotion_id, "JHN.3.16", "JHN.3.16")
        await repository.update_devotion_status(devotion_id, DevotionStatus.READY)
        await repository.insert_daily_lesson_schedule(lesson_date, devotion_id)
        return devotion_id

    return in_database(_write)


def count_devotions() -> int:
    return in_database(lambda session: session.fetchval("SELECT count(*) FROM devotion.devotions"))


def questions_row(source_date: str, count: int) -> dict[str, str]:
    return csv_row(source_date, **{f"reflect_{suffix}": "|".join(f"{suffix} {number}" for number in range(1, count + 1)) for suffix in LOCALE_SUFFIXES})


def test_one_to_three_questions_are_imported_in_order_and_complete(tmp_path: Path) -> None:
    path = write_csv(tmp_path, [questions_row("2026-03-01", 1), questions_row("2026-03-02", 2), questions_row("2026-03-03", 3)])

    result = run("--csv-path", str(path))

    assert result.exit_code == 0, result.output
    lessons = read_lessons()
    assert [len(lesson.questions) for lesson in lessons.values()] == [1, 2, 3]
    last = lessons[date(2193, 6, 3)]
    assert [(question.position, {item.locale_code: item.prompt for item in question.translations}) for question in last.questions] == [
        (1, {"zh-Hant-TW": "zh_hant_tw 1", "zh-Hans-CN": "zh_hans_cn 1", "en": "en 1"}),
        (2, {"zh-Hant-TW": "zh_hant_tw 2", "zh-Hans-CN": "zh_hans_cn 2", "en": "en 2"}),
        (3, {"zh-Hant-TW": "zh_hant_tw 3", "zh-Hans-CN": "zh_hans_cn 3", "en": "en 3"}),
    ]
    english = next(item for item in last.translations if item.locale_code == "en")
    assert (english.reflect, english.apply, english.pray) == (["en 1", "en 2", "en 3"], "apply en", "pray en")
    locales = in_database(lambda session: DevotionRepository(session).list_active_locales())
    assert all(lesson.status == DevotionStatus.READY and find_publication_gaps(lesson, locales).is_complete for lesson in lessons.values())


def test_gaps_in_the_protected_week_are_filled_around_existing_lessons(tmp_path: Path) -> None:
    today, day_six = schedule_existing(TODAY), schedule_existing(date(2193, 6, 7))
    path = write_csv(tmp_path, [questions_row("2026-03-02", 2), questions_row("2026-03-06", 2)])

    result = run("--csv-path", str(path), "--start-date", "2193-06-02")

    assert result.exit_code == 0, result.output
    lessons = read_lessons()
    assert sorted(lessons) == [TODAY, date(2193, 6, 2), date(2193, 6, 6), date(2193, 6, 7)]
    assert (lessons[TODAY].id, lessons[date(2193, 6, 7)].id) == (today, day_six)


def test_only_unprotected_lessons_are_replaced(tmp_path: Path) -> None:
    day_six, day_seven = schedule_existing(date(2193, 6, 7)), schedule_existing(date(2193, 6, 8))
    both = write_csv(tmp_path, [questions_row("2026-03-01", 2), questions_row("2026-03-02", 2)])
    before = count_devotions()

    for mode in (("--dry-run",), ()):
        rejected = run("--csv-path", str(both), "--start-date", "2193-06-07", "--replace-schedule", *mode)
        assert rejected.exit_code != 0 and "cannot be replaced: 2193-06-07" in rejected.output
    assert {day: lesson.id for day, lesson in read_lessons().items()} == {date(2193, 6, 7): day_six, date(2193, 6, 8): day_seven}

    one = write_csv(tmp_path, [questions_row("2026-03-01", 2)])
    dry_run = run("--csv-path", str(one), "--start-date", "2193-06-08", "--replace-schedule", "--dry-run")
    assert dry_run.exit_code == 0 and "Would create 0 Daily lessons, replace 1" in dry_run.output
    assert count_devotions() == before

    replaced = run("--csv-path", str(one), "--start-date", "2193-06-08", "--replace-schedule")
    assert replaced.exit_code == 0, replaced.output
    lessons = read_lessons()
    assert lessons[date(2193, 6, 7)].id == day_six and lessons[date(2193, 6, 8)].id != day_seven
    in_database(lambda session: session.execute("DELETE FROM devotion.devotions WHERE id = $1", day_seven))
