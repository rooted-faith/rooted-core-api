"""
Complete a Daily devotion atomically (ROO-453, ADR 0020), through HTTP against real PostgreSQL and Redis.

Each request runs on its own Session and commits or rolls back as CoreRequestMiddleware does: handled API errors commit,
unexpected exceptions roll back. The server clock is controlled. Skipped when PostgreSQL or Docker is unavailable.
"""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from dependency_injector import providers
from fastapi import FastAPI, Request

from portal.application.auth.results import HeaderInfo
from portal.application.devotion.daily_devotion_completion_service import DailyDevotionCompletionService
from portal.application.devotion.daily_lesson_start_service import DailyLessonStartService
from portal.application.devotion.devotion_service import DevotionService
from portal.config import settings
from portal.container import Container
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.cache.start_evidence_cache import StartEvidenceCache
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.consts.cache_keys import CacheKeys
from portal.libs.contexts.request_context import RequestContext, reset_request_context, set_request_context
from portal.libs.contexts.request_session_context import reset_request_session, set_request_session
from portal.libs.contexts.user_context import UserContext, reset_user_context, set_user_context
from portal.libs.database import RedisPool, Session
from portal.libs.database.aio_pg import PostgresConnection
from portal.libs.database.session_proxy import SessionProxy
from portal.routers.apis.v1 import devotion as devotion_router_module
from tests.fixtures.redis_server import redis_url as redis_url
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_reflection_questions

TORONTO = "America/Toronto"
TAIPEI = "Asia/Taipei"
ENCOUNTER_MESSAGE = "今日已與主相遇"


@dataclass(frozen=True)
class Lesson:
    date: date
    question_ids: list[UUID]


class StreakWriteFails(DevotionRepository):
    """Storage that fails at the last step of a completion, after the response and Encounter day were written."""

    async def save_encounter_streak(self, streak):
        raise RuntimeError("streak storage failed")


class Gate:
    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.release = asyncio.Event()


class PausesBeforeStreakWrite(DevotionRepository):
    """Storage that holds a legacy Encounter write open after it read the streak, until the test releases it."""

    gate = Gate()

    async def save_encounter_streak(self, streak):
        self.gate.reached.set()
        await self.gate.release.wait()
        await super().save_encounter_streak(streak)


class Rows:
    """Rows committed for one test, removed afterwards. Setup writes use fetchval so that no transaction stays open."""

    def __init__(self, session: Session, locale_id: UUID):
        self.session = session
        self.locale_id = locale_id
        self.auth_user_ids: list[UUID] = []
        self.devotion_ids: list[UUID] = []
        self.dates: list[date] = []

    async def reader(self) -> UUID:
        auth_user_id = await self.session.fetchval(
            "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
        )
        self.auth_user_ids.append(auth_user_id)
        await self.session.fetchval("INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id)
        return auth_user_id

    async def lesson(self, lesson_date: date, question_count: int) -> Lesson:
        devotion_id = await self.session.fetchval(
            "INSERT INTO devotion.devotions (passage_start, passage_end, status) VALUES ('JHN.3.16', 'JHN.3.16', 'ready') RETURNING id"
        )
        self.devotion_ids.append(devotion_id)
        await self.session.fetchval(
            "INSERT INTO devotion.translations (devotion_id, locale_id, reflect, apply, pray) VALUES ($1, $2, '[]'::jsonb, 'Apply', 'Pray') RETURNING id",
            devotion_id,
            self.locale_id,
        )
        question_ids = []
        for position in range(1, question_count + 1):
            question_id = await self.session.fetchval(
                "INSERT INTO devotion.reflection_questions (devotion_id, position) VALUES ($1, $2) RETURNING id", devotion_id, position
            )
            await self.session.fetchval(
                "INSERT INTO devotion.reflection_question_translations (question_id, locale_id, prompt) VALUES ($1, $2, $3) RETURNING id",
                question_id,
                self.locale_id,
                f"Prompt {position}",
            )
            question_ids.append(question_id)
        self.dates.append(lesson_date)
        await self.session.fetchval("INSERT INTO devotion.daily_lesson_schedule (date, devotion_id) VALUES ($1, $2) RETURNING id", lesson_date, devotion_id)
        return Lesson(date=lesson_date, question_ids=question_ids)

    async def free_week(self) -> date:
        """A date whose surrounding week has no schedule, so tests on a shared database never meet."""
        while True:
            candidate = date(random.randint(2400, 2999), 9, 9)
            taken = await self.session.fetchval(
                "SELECT count(*) FROM devotion.daily_lesson_schedule WHERE date BETWEEN $1 AND $2", candidate - timedelta(days=7), candidate + timedelta(days=7)
            )
            if not taken:
                return candidate

    async def cleanup(self) -> None:
        for auth_user_id in self.auth_user_ids:
            await self.session.fetchval("DELETE FROM app.\"user\" WHERE auth_user_id = $1 RETURNING id", auth_user_id)
            await self.session.fetchval("DELETE FROM auth.\"user\" WHERE id = $1 RETURNING id", auth_user_id)
        for lesson_date in self.dates:
            await self.session.fetchval("DELETE FROM devotion.daily_lesson_schedule WHERE date = $1 RETURNING id", lesson_date)
        for devotion_id in self.devotion_ids:
            await self.session.fetchval("DELETE FROM devotion.devotions WHERE id = $1 RETURNING id", devotion_id)


class World:
    """Readers' apps talking to the API, with a server clock, storage faults and a Redis connection the test controls."""

    def __init__(self, client: httpx.AsyncClient, rows: Rows, connect: Callable[..., None]):
        self.client = client
        self.rows = rows
        self._connect = connect
        self.now = datetime.now(ZoneInfo("UTC"))
        self.base_date = date(2400, 9, 9)

    def at(self, lesson_date: date, local_time: str, time_zone: str = TORONTO) -> "World":
        self.now = datetime.combine(lesson_date, time.fromisoformat(local_time), tzinfo=ZoneInfo(time_zone))
        return self

    def day(self, offset: int = 0) -> date:
        return self.base_date + timedelta(days=offset)

    def connect_redis(self, url: str) -> None:
        self._connect(url)

    def fail_streak_writes(self) -> None:
        self._connect(None, StreakWriteFails)

    def pause_legacy_streak_writes(self) -> Gate:
        PausesBeforeStreakWrite.gate = Gate()
        self._connect(None, legacy_repository_class=PausesBeforeStreakWrite)
        return PausesBeforeStreakWrite.gate

    async def reader(self) -> UUID:
        return await self.rows.reader()

    async def lesson(self, offset: int = 0, question_count: int = 2) -> Lesson:
        return await self.rows.lesson(self.day(offset), question_count)

    async def complete(
        self,
        reader: UUID,
        lesson: Lesson,
        answers: list[dict] | None = None,
        body: str | None = None,
        time_zone: str | None = TORONTO,
        lesson_date: date | None = None,
    ) -> httpx.Response:
        if answers is None:
            answers = [{"question_id": str(question_id), "answer": f"Answer {n}"} for n, question_id in enumerate(lesson.question_ids, start=1)]
        payload = {"answers": answers} if body is None else {"answers": answers, "body": body}
        return await self.client.post(f"/devotion/lessons/{lesson_date or lesson.date}/complete", json=payload, headers=self._headers(reader, time_zone))

    async def completed(self, reader: UUID, lesson: Lesson, **kwargs) -> dict:
        response = await self.complete(reader, lesson, **kwargs)
        assert response.status_code == 200, response.text
        return response.json()

    async def start(self, reader: UUID, lesson_date: date, time_zone: str = TORONTO) -> httpx.Response:
        return await self.client.post(f"/devotion/lessons/{lesson_date}/start", headers=self._headers(reader, time_zone))

    async def save_legacy(self, reader: UUID, lesson_date: date, reflects: list[str], body: str | None = None) -> httpx.Response:
        return await self.client.put(
            "/devotion/notes", json={"date": str(lesson_date), "body": body, "reflects": reflects}, headers=self._headers(reader, TORONTO)
        )

    async def record_legacy_encounter(self, reader: UUID, lesson_date: date) -> httpx.Response:
        return await self.client.post("/devotion/encounters", json={"date": str(lesson_date)}, headers=self._headers(reader, TORONTO))

    async def note(self, reader: UUID, lesson_date: date) -> httpx.Response:
        return await self.client.get(f"/devotion/notes/{lesson_date}", headers=self._headers(reader, None))

    async def rhythm(self, reader: UUID, reader_date: date) -> dict:
        response = await self.client.get("/devotion/rhythm", params={"date": str(reader_date)}, headers=self._headers(reader, None))
        assert response.status_code == 200, response.text
        return response.json()

    @staticmethod
    def _headers(reader: UUID | None, time_zone: str | None) -> dict[str, str]:
        headers = {} if reader is None else {"X-Test-Reader": str(reader)}
        if time_zone is not None:
            headers["X-Timezone"] = time_zone
        return headers


@pytest_asyncio.fixture
async def world(redis_url, monkeypatch) -> AsyncIterator[World]:
    setup = await open_session_or_skip()
    await skip_unless_reflection_questions(setup, close_on_skip=True)
    locale_id = await setup.fetchval(
        "SELECT id FROM public.system_locale WHERE language_code = 'en' AND script_code IS NULL AND region_code IS NULL AND is_deleted = false"
    )
    rows = Rows(setup, locale_id)
    monkeypatch.setattr(CacheKeys, "NAMESPACE", f"rooted-complete-{uuid4().hex}")
    monkeypatch.setattr(settings, "REDIS_DB", 0)
    container = Container()
    container.wire(modules=[devotion_router_module.__name__])
    redis_clients = []
    current = {"url": redis_url}

    def clock() -> datetime:
        return built.now

    def connect(
        url: str | None, repository_class: type[DevotionRepository] = DevotionRepository, legacy_repository_class: type[DevotionRepository] = DevotionRepository
    ) -> None:
        if url is not None:
            current["url"] = url
        monkeypatch.setattr(settings, "REDIS_URL", current["url"])
        pool = RedisPool()
        redis_clients.append(pool.create())
        repository = repository_class(SessionProxy())
        end_users = EndUserRepository(SessionProxy())
        start_service = DailyLessonStartService(start_evidence_store=StartEvidenceCache(pool), end_user_repository=end_users, now_provider=clock)
        container.daily_lesson_start_service.override(providers.Object(start_service))
        container.devotion_service.override(providers.Object(DevotionService(legacy_repository_class(SessionProxy()), end_users, now_provider=clock)))
        container.daily_devotion_completion_service.override(
            providers.Object(
                DailyDevotionCompletionService(
                    devotion_repository=repository, end_user_repository=end_users, daily_lesson_start_service=start_service, now_provider=clock
                )
            )
        )

    app = FastAPI()

    @app.exception_handler(ApiBaseException)
    async def handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    @app.middleware("http")
    async def like_core_request_middleware(request: Request, call_next: Callable[[Request], Awaitable]):
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        session_token = set_request_session(session)
        reader = request.headers.get("X-Test-Reader")
        user_token = set_user_context(UserContext(user_id=UUID(reader) if reader else None))
        request_token = set_request_context(
            RequestContext(headers=HeaderInfo(time_zone=request.headers.get("X-Timezone")), resolved_locale_code="en", resolved_locale_id=locale_id)
        )
        try:
            response = await call_next(request)
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()
            return response
        finally:
            reset_request_context(request_token)
            reset_user_context(user_token)
            reset_request_session(session_token)
            await session.close()

    app.include_router(devotion_router_module.router, prefix="/devotion")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
            built = World(client, rows, connect)
            built.base_date = await rows.free_week()
            connect(redis_url)
            yield built
    finally:
        container.unwire()
        for redis_client in redis_clients:
            await redis_client.aclose()
        await rows.cleanup()
        await setup.close()


def _answers(note: dict) -> list[tuple[str, str]]:
    return [(answer["questionId"], answer["answer"]) for answer in note["answers"]]


@pytest.mark.asyncio
async def test_completing_today_saves_the_response_and_credits_the_encounter_day(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "21:00")

    result = await world.completed(reader, lesson, body="  Grateful today  ")

    assert result["alreadyCompleted"] is False
    assert result["encounter"] == {"date": str(lesson.date), "currentStreak": 1, "longestStreak": 1, "welcomeBack": False, "message": ENCOUNTER_MESSAGE}
    assert result["note"]["body"] == "Grateful today"
    assert _answers(result["note"]) == [(str(lesson.question_ids[0]), "Answer 1"), (str(lesson.question_ids[1]), "Answer 2")]
    assert result["note"]["reflects"] == ["Answer 1", "Answer 2"]
    saved = await world.note(reader, lesson.date)
    assert saved.json() == result["note"]
    rhythm = await world.rhythm(reader, lesson.date)
    assert rhythm == {"currentStreak": 1, "longestStreak": 1, "completedDates": [str(lesson.date)]}


async def _nothing_saved(world: World, reader: UUID, lesson_date: date) -> None:
    assert (await world.note(reader, lesson_date)).status_code == 404
    assert (await world.rhythm(reader, lesson_date))["completedDates"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("question_count", [1, 3])
async def test_every_scheduled_question_count_can_be_completed(world: World, question_count: int):
    reader = await world.reader()
    lesson = await world.lesson(question_count=question_count)
    world.at(lesson.date, "08:00")

    result = await world.completed(reader, lesson)

    assert [answer for _, answer in _answers(result["note"])] == [f"Answer {n}" for n in range(1, question_count + 1)]
    assert result["note"]["body"] is None


def _unrelated(lesson: Lesson) -> list[dict]:
    return [{"question_id": str(lesson.question_ids[0]), "answer": "A"}, {"question_id": str(uuid4()), "answer": "B"}]


def _duplicate(lesson: Lesson) -> list[dict]:
    first, second = lesson.question_ids
    return [{"question_id": str(first), "answer": "A"}, {"question_id": str(first), "answer": "B"}, {"question_id": str(second), "answer": "C"}]


def _missing(lesson: Lesson) -> list[dict]:
    return [{"question_id": str(lesson.question_ids[1]), "answer": "B"}]


def _blank(lesson: Lesson) -> list[dict]:
    first, second = lesson.question_ids
    return [{"question_id": str(first), "answer": "A"}, {"question_id": str(second), "answer": "   "}]


def _null(lesson: Lesson) -> list[dict]:
    first, second = lesson.question_ids
    return [{"question_id": str(first), "answer": "A"}, {"question_id": str(second), "answer": None}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "error_code"),
    [
        (_unrelated, "REFLECTION_ANSWERS_MISMATCH"),
        (_duplicate, "REFLECTION_ANSWERS_MISMATCH"),
        (_missing, "LESSON_NOTE_REFLECTS_INCOMPLETE"),
        (_blank, "LESSON_NOTE_REFLECTS_INCOMPLETE"),
        (_null, "LESSON_NOTE_REFLECTS_INCOMPLETE"),
        (lambda lesson: [], "LESSON_NOTE_REFLECTS_INCOMPLETE"),
    ],
    ids=["unrelated", "duplicate", "missing", "blank", "null", "none"],
)
async def test_answers_must_cover_exactly_the_scheduled_questions(world: World, answers, error_code: str):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    response = await world.complete(reader, lesson, answers=answers(lesson), body="Notes")

    assert (response.status_code, response.json()["error_code"]) == (400, error_code)
    await _nothing_saved(world, reader, lesson.date)


@pytest.mark.asyncio
async def test_a_whitespace_note_is_saved_as_no_note(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    result = await world.completed(reader, lesson, body="  \n ")

    assert result["note"]["body"] is None


@pytest.mark.asyncio
async def test_unknown_fields_are_refused(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    response = await world.client.post(
        f"/devotion/lessons/{lesson.date}/complete", json={"answers": [], "reflects": ["A", "B"]}, headers=world._headers(reader, TORONTO)
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_date_without_a_scheduled_lesson_cannot_be_completed(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(world.day(1), "08:00")

    response = await world.complete(reader, lesson, lesson_date=world.day(1))

    assert (response.status_code, response.json()["error_code"]) == (404, "DATE_NOT_SCHEDULED")


@pytest.mark.asyncio
@pytest.mark.parametrize("time_zone", [None, "Mars/Phobos", "localtime"])
async def test_completion_requires_an_iana_time_zone(world: World, time_zone: str | None):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    response = await world.complete(reader, lesson, time_zone=time_zone)

    assert (response.status_code, response.json()["error_code"]) == (400, "INVALID_TIME_ZONE")
    await _nothing_saved(world, reader, lesson.date)


@pytest.mark.asyncio
async def test_guests_cannot_complete(world: World):
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    assert (await world.complete(None, lesson)).status_code == 401


@pytest.mark.asyncio
async def test_each_reader_completes_their_own_response(world: World):
    alice, bob = await world.reader(), await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    await world.completed(alice, lesson, body="Alice's notes")

    assert (await world.note(bob, lesson.date)).status_code == 404
    assert (await world.rhythm(bob, lesson.date))["completedDates"] == []
    bobs = await world.completed(bob, lesson, answers=[{"question_id": str(q), "answer": "Bob"} for q in lesson.question_ids])
    assert bobs["alreadyCompleted"] is False
    assert (await world.note(alice, lesson.date)).json()["body"] == "Alice's notes"


@pytest.mark.asyncio
async def test_replaying_a_completion_returns_its_outcome_and_credits_the_day_once(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")
    first = await world.completed(reader, lesson, body="Notes")

    replay = await world.completed(reader, lesson, body="Notes")

    assert replay["alreadyCompleted"] is True
    assert replay["note"] == first["note"]
    assert replay["encounter"] == first["encounter"]
    assert await world.rhythm(reader, lesson.date) == {"currentStreak": 1, "longestStreak": 1, "completedDates": [str(lesson.date)]}


@pytest.mark.asyncio
async def test_a_replay_after_a_lost_response_and_a_later_edit_keeps_the_edit(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")
    await world.completed(reader, lesson, body="First draft")  # the app never saw this answer
    edited = await world.save_legacy(reader, lesson.date, ["Edited 1", "Edited 2"], body="Edited notes")
    assert edited.status_code == 200, edited.text

    replay = await world.completed(reader, lesson, body="First draft")

    assert replay["alreadyCompleted"] is True
    assert replay["note"]["body"] == "Edited notes"
    assert [answer for _, answer in _answers(replay["note"])] == ["Edited 1", "Edited 2"]
    assert (await world.note(reader, lesson.date)).json() == replay["note"]
    assert (await world.rhythm(reader, lesson.date))["currentStreak"] == 1


@pytest.mark.asyncio
async def test_an_existing_encounter_day_keeps_its_credit_and_gains_the_response(world: World):
    reader = await world.reader()
    yesterday, today = await world.lesson(-1), await world.lesson()
    world.at(yesterday.date, "08:00")
    await world.completed(reader, yesterday)
    world.at(today.date, "08:00")
    assert (await world.record_legacy_encounter(reader, today.date)).status_code == 200

    result = await world.completed(reader, today, body="Notes")

    assert result["alreadyCompleted"] is False
    assert (result["encounter"]["currentStreak"], result["encounter"]["longestStreak"]) == (2, 2)
    assert (await world.note(reader, today.date)).json()["body"] == "Notes"
    assert await world.rhythm(reader, today.date) == {"currentStreak": 2, "longestStreak": 2, "completedDates": [str(yesterday.date), str(today.date)]}


@pytest.mark.asyncio
async def test_a_response_saved_without_an_encounter_is_replaced_and_credited(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")
    assert (await world.save_legacy(reader, lesson.date, ["Old 1", "Old 2"], body="Old notes")).status_code == 200

    result = await world.completed(reader, lesson, body="New notes")

    assert result["alreadyCompleted"] is False
    assert result["note"]["body"] == "New notes"
    assert [answer for _, answer in _answers(result["note"])] == ["Answer 1", "Answer 2"]
    assert (await world.rhythm(reader, lesson.date))["completedDates"] == [str(lesson.date)]


@pytest.mark.asyncio
async def test_returning_after_a_gap_is_welcomed_back(world: World):
    reader = await world.reader()
    earlier, lesson = await world.lesson(-3), await world.lesson()
    world.at(earlier.date, "08:00")
    await world.completed(reader, earlier)
    world.at(lesson.date, "08:00")

    result = await world.completed(reader, lesson)

    assert result["encounter"] == {"date": str(lesson.date), "currentStreak": 1, "longestStreak": 1, "welcomeBack": True, "message": ENCOUNTER_MESSAGE}


@pytest.mark.asyncio
async def test_a_start_at_2358_lets_the_reader_finish_at_0008_for_the_original_date(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "23:58")
    assert (await world.start(reader, lesson.date)).status_code == 200

    world.at(world.day(1), "00:08")
    result = await world.completed(reader, lesson)

    assert result["note"]["date"] == str(lesson.date)
    assert result["encounter"]["date"] == str(lesson.date)
    assert result["encounter"]["currentStreak"] == 1
    assert (await world.rhythm(reader, world.day(1)))["completedDates"] == [str(lesson.date)]


@pytest.mark.asyncio
async def test_yesterday_cannot_be_completed_without_a_start_before_midnight(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(world.day(1), "00:08")

    response = await world.complete(reader, lesson)

    assert (response.status_code, response.json()["error_code"]) == (400, "LESSON_COMPLETION_NOT_ELIGIBLE")
    await _nothing_saved(world, reader, lesson.date)


@pytest.mark.asyncio
async def test_the_grace_period_ends_at_0030_in_the_starting_zone(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "23:58")
    await world.start(reader, lesson.date)

    # The device moved to Taipei, where it is already midday; the Toronto deadline still applies.
    world.at(world.day(1), "00:30")
    response = await world.complete(reader, lesson, time_zone=TAIPEI)

    assert (response.status_code, response.json()["error_code"]) == (400, "LESSON_COMPLETION_NOT_ELIGIBLE")
    await _nothing_saved(world, reader, lesson.date)


@pytest.mark.asyncio
async def test_a_future_lesson_cannot_be_completed(world: World):
    reader = await world.reader()
    tomorrow = await world.lesson(1)
    world.at(world.day(), "23:00")

    response = await world.complete(reader, tomorrow)

    assert (response.status_code, response.json()["error_code"]) == (400, "LESSON_COMPLETION_NOT_ELIGIBLE")


@pytest.mark.asyncio
async def test_a_completion_whose_response_was_lost_can_be_reconciled_after_the_deadline(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "23:58")
    await world.start(reader, lesson.date)
    world.at(world.day(1), "00:08")
    first = await world.completed(reader, lesson)

    world.at(world.day(1), "00:40")
    replay = await world.completed(reader, lesson)

    assert replay["alreadyCompleted"] is True
    assert replay["note"] == first["note"]


@asynccontextmanager
async def _refusing_redis():
    server = await asyncio.start_server(lambda reader, writer: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    yield f"redis://127.0.0.1:{port}"


@pytest.mark.asyncio
async def test_a_redis_outage_never_blocks_same_day_completion(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "23:59")
    async with _refusing_redis() as broken_url:
        world.connect_redis(broken_url)

        result = await world.completed(reader, lesson)

    assert result["alreadyCompleted"] is False


@pytest.mark.asyncio
async def test_a_redis_outage_during_the_grace_period_asks_for_a_retry_that_then_succeeds(world: World, redis_url):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "23:58")
    await world.start(reader, lesson.date)
    world.at(world.day(1), "00:08")
    async with _refusing_redis() as broken_url:
        world.connect_redis(broken_url)

        undecided = await world.complete(reader, lesson)

        assert (undecided.status_code, undecided.json()["error_code"]) == (503, "START_EVIDENCE_UNAVAILABLE")
        await _nothing_saved(world, reader, lesson.date)

    world.connect_redis(redis_url)
    world.at(world.day(1), "00:10")
    assert (await world.completed(reader, lesson))["alreadyCompleted"] is False


@pytest.mark.asyncio
async def test_a_late_completion_joins_a_newer_encounter_without_losing_it(world: World):
    reader = await world.reader()
    lessons = [await world.lesson(offset) for offset in (-2, -1, 0, 1)]
    for lesson in lessons[:2]:
        world.at(lesson.date, "08:00")
        await world.completed(reader, lesson)
    world.at(lessons[2].date, "23:58")
    await world.start(reader, lessons[2].date)
    # Just after midnight the reader completes the new day first, then finishes the lesson begun before midnight.
    world.at(lessons[3].date, "00:05")
    newer = await world.completed(reader, lessons[3])
    assert (newer["encounter"]["currentStreak"], newer["encounter"]["longestStreak"]) == (1, 2)
    world.at(lessons[3].date, "00:08")

    late = await world.completed(reader, lessons[2])

    assert (late["encounter"]["currentStreak"], late["encounter"]["longestStreak"]) == (4, 4)
    assert await world.rhythm(reader, lessons[3].date) == {"currentStreak": 4, "longestStreak": 4, "completedDates": [str(lesson.date) for lesson in lessons]}


@pytest.mark.asyncio
async def test_a_late_completion_keeps_a_longer_earlier_run_as_the_longest(world: World):
    reader = await world.reader()
    run = [await world.lesson(offset) for offset in (-6, -5, -4)]
    for lesson in run:
        world.at(lesson.date, "08:00")
        await world.completed(reader, lesson)
    lesson, today = await world.lesson(-1), await world.lesson()
    world.at(lesson.date, "23:58")
    await world.start(reader, lesson.date)
    world.at(today.date, "00:05")
    await world.completed(reader, today)
    world.at(today.date, "00:08")

    late = await world.completed(reader, lesson)

    assert (late["encounter"]["currentStreak"], late["encounter"]["longestStreak"]) == (2, 3)


@pytest.mark.asyncio
async def test_concurrent_identical_completions_save_one_response_and_credit_once(world: World):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")

    responses = await asyncio.gather(*(world.complete(reader, lesson, body="Notes") for _ in range(6)))

    assert [response.status_code for response in responses] == [200] * 6
    assert sorted(response.json()["alreadyCompleted"] for response in responses) == [False] + [True] * 5
    assert len({response.json()["note"]["id"] for response in responses}) == 1
    assert await world.rhythm(reader, lesson.date) == {"currentStreak": 1, "longestStreak": 1, "completedDates": [str(lesson.date)]}


@pytest.mark.asyncio
async def test_concurrent_completions_of_yesterday_and_today_count_both_days(world: World):
    reader = await world.reader()
    yesterday, today = await world.lesson(-1), await world.lesson()
    world.at(yesterday.date, "23:58")
    await world.start(reader, yesterday.date)
    world.at(today.date, "00:08")

    responses = await asyncio.gather(world.complete(reader, yesterday), world.complete(reader, today))

    assert [response.status_code for response in responses] == [200, 200]
    assert await world.rhythm(reader, today.date) == {"currentStreak": 2, "longestStreak": 2, "completedDates": [str(yesterday.date), str(today.date)]}


@pytest.mark.asyncio
async def test_a_late_completion_racing_a_legacy_encounter_for_today_counts_both_days(world: World):
    reader = await world.reader()
    yesterday, today = await world.lesson(-1), await world.lesson()
    world.at(yesterday.date, "23:58")
    await world.start(reader, yesterday.date)
    world.at(today.date, "00:08")

    gate = world.pause_legacy_streak_writes()

    # The legacy write has counted from a streak without yesterday; the completion arrives before it stores its count.
    legacy = asyncio.create_task(world.record_legacy_encounter(reader, today.date))
    await asyncio.wait_for(gate.reached.wait(), timeout=5)
    completing = asyncio.create_task(world.complete(reader, yesterday))
    await asyncio.wait({completing}, timeout=1)
    gate.release.set()

    assert [(await task).status_code for task in (legacy, completing)] == [200, 200]
    assert await world.rhythm(reader, today.date) == {"currentStreak": 2, "longestStreak": 2, "completedDates": [str(yesterday.date), str(today.date)]}


@pytest.mark.asyncio
async def test_a_storage_failure_rolls_back_the_whole_completion(world: World, redis_url):
    reader = await world.reader()
    lesson = await world.lesson()
    world.at(lesson.date, "08:00")
    world.fail_streak_writes()

    failed = await world.complete(reader, lesson, body="Notes")

    assert failed.status_code == 500
    await _nothing_saved(world, reader, lesson.date)
    world.connect_redis(redis_url)
    retried = await world.completed(reader, lesson, body="Notes")
    assert retried["alreadyCompleted"] is False
    assert (await world.rhythm(reader, lesson.date))["completedDates"] == [str(lesson.date)]
