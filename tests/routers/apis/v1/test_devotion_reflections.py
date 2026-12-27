"""Reflection questions and answers through the public HTTP routes, backed by real PostgreSQL repositories (ROO-447)."""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from dependency_injector import providers
from fastapi import FastAPI, Request

from portal.application.auth.results import HeaderInfo
from portal.application.devotion.devotion_service import DevotionService
from portal.application.journal.timeline_service import JournalTimelineService
from portal.container import Container
from portal.domain.bible.entities import BibleChapter, BibleVerse
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.infrastructure.persistence.repositories.journal.timeline_repository import JournalTimelineRepository
from portal.libs.contexts.request_context import RequestContext
from portal.libs.contexts.user_context import UserContext
from portal.libs.database import Session
from portal.routers.admin.v1.content import daily_lesson_schedule as schedule_router_module
from portal.routers.admin.v1.content import devotion as admin_devotion_router_module
from portal.routers.apis.v1 import devotion as devotion_router_module
from portal.routers.apis.v1 import journal_timeline as journal_timeline_router_module
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture
from tests.infrastructure.persistence.db import skip_unless_reflection_questions

DAY = date(2197, 5, 1)
EDITING_TIME = datetime(2197, 4, 1, 12, tzinfo=timezone.utc)
NEXT_WEEK = DAY + timedelta(days=7)
LOCALES = ("en", "zh-Hant-TW", "zh-Hans-CN")
PROMPTS = {
    "en": ["What is God saying?", "How will you respond?"],
    "zh-Hant-TW": ["神在說什麼？", "你要如何回應？"],
    "zh-Hans-CN": ["神在说什么？", "你要如何回应？"],
}


class JohnThree:
    async def get_chapter(self, book_id: UUID, chapter: int) -> BibleChapter:
        return BibleChapter(
            bible_version_id=uuid4(),
            youversion_bible_id="test",
            bible_title="Test",
            book_id=book_id,
            book_code="JHN",
            book_name="John",
            chapter=chapter,
            verses=[BibleVerse(passage_id="JHN.3.16", verse=16, lines=[])],
        )


class World:
    """One app with a switchable reader, locale, and clock. Editors author through the Admin routes."""

    def __init__(self, session: Session, client: httpx.AsyncClient) -> None:
        self.session = session
        self.client = client
        self.reader: UUID | None = None
        self.locale_code = "en"
        self.today = DAY
        self.now: datetime | None = None

    async def add_reader(self) -> UUID:
        auth_user_id = await self.session.fetchval(
            "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
        )
        await self.session.fetchval("INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id)
        return auth_user_id

    async def edit(self, method: str, path: str, body: dict | None = None) -> dict | None:
        """Editors work before their Daily lessons become protected, whatever day the reader is on."""
        reader_now, self.now = self.now, EDITING_TIME
        try:
            response = await self.client.request(method, f"/admin{path}", json=body)
        finally:
            self.now = reader_now
        assert response.status_code in {200, 201, 204}, response.text
        return response.json() if response.content else None

    async def translate(self, devotion_id: str, prompts: dict[str, list[str]]) -> None:
        for locale_code, reflect in prompts.items():
            saved = await self.edit("PUT", f"/devotions/{devotion_id}/translations/{locale_code}", {"reflect": reflect, "apply": "Apply", "pray": "Pray"})
            assert saved["reflect"] == reflect

    async def publish_devotion(self, *dates: date, prompts: dict[str, list[str]] = PROMPTS) -> str:
        devotion_id = (await self.edit("POST", "/devotions", {"passage_start": "JHN.3.16", "passage_end": "JHN.3.16"}))["id"]
        await self.translate(devotion_id, prompts)
        await self.edit("POST", f"/devotions/{devotion_id}/publish")
        for lesson_date in dates:
            await self.edit("POST", f"/schedule/{lesson_date}", {"devotion_id": devotion_id})
        return devotion_id

    async def reorder(self, *question_ids: str) -> None:
        cases = " ".join(f"WHEN '{UUID(question_id)}' THEN {position}" for position, question_id in enumerate(question_ids, start=1))
        await self.session.execute(
            f"UPDATE devotion.reflection_questions SET position = CASE id {cases} END WHERE id = ANY($1)", [UUID(question_id) for question_id in question_ids]
        )

    async def lesson(self, lesson_date: date = DAY, locale_code: str = "en") -> dict:
        self.locale_code = locale_code
        response = await self.client.get(f"/devotion/lessons/{lesson_date}")
        assert response.status_code == 200, response.text
        return response.json()

    async def save(self, reflects: list[str], lesson_date: date = DAY, body: str | None = None) -> httpx.Response:
        self.today = lesson_date
        return await self.client.put("/devotion/notes", json={"date": str(lesson_date), "body": body, "reflects": reflects}, headers={"X-Timezone": "UTC"})

    async def journal(self, locale_code: str = "en", **params: str) -> list[dict]:
        self.locale_code = locale_code
        response = await self.client.get("/journal/timeline", params=params)
        assert response.status_code == 200, response.text
        return response.json()["items"]


def _ids(lesson: dict) -> list[str]:
    return [question["id"] for question in lesson["questions"]]


@pytest_asyncio.fixture
async def world(monkeypatch, rolled_back_db_session) -> AsyncIterator[World]:  # noqa: F811 - pytest fixture
    session = rolled_back_db_session
    await skip_unless_reflection_questions(session)
    repository = DevotionRepository(session)
    locales = {locale.code: locale for locale in await repository.list_active_locales()}
    if set(locales) != set(LOCALES):
        pytest.skip("The three launch locales are not seeded")
    # Books for every reader language, so the lesson resolves whichever Bible the database already holds.
    for language_tag in ("en", "zh"):
        version_id = await session.fetchval(
            "INSERT INTO bible.versions (youversion_bible_id, abbreviation, title, localized_title, language_tag, is_active)"
            " VALUES ($1, 'T', 'T', 'T', $2, true) RETURNING id",
            uuid4().hex[:16],
            language_tag,
        )
        await session.execute(
            "INSERT INTO bible.books (bible_version_id, book_code, title, canon, sequence, chapter_count) VALUES ($1, 'JHN', 'John', 'new_testament', 43, 21)",
            version_id,
        )

    now: Callable[[], datetime] = lambda: built.now or datetime(built.today.year, built.today.month, built.today.day, 12, tzinfo=timezone.utc)
    end_users = EndUserRepository(session)
    service = DevotionService(repository, end_users, now_provider=now, bible_service=JohnThree())
    container = Container()
    container.wire(
        modules=[module.__name__ for module in (devotion_router_module, journal_timeline_router_module, admin_devotion_router_module, schedule_router_module)]
    )
    container.devotion_service.override(providers.Object(service))
    container.journal_timeline_service.override(
        providers.Object(JournalTimelineService(timeline_repository=JournalTimelineRepository(session), end_user_repository=end_users))
    )
    for module in (devotion_router_module, journal_timeline_router_module):
        monkeypatch.setattr(module, "get_user_context", lambda: UserContext(user_id=built.reader) if built.reader else None)
        monkeypatch.setattr(module, "get_resolved_locale_id", lambda: locales[built.locale_code].id)
        monkeypatch.setattr(module, "get_resolved_locale_code", lambda: built.locale_code)

    app = FastAPI()

    @app.middleware("http")
    async def set_request_context(request: Request, call_next: Callable[[Request], Awaitable]):
        headers = HeaderInfo(time_zone=request.headers.get("X-Timezone"))
        monkeypatch.setattr(devotion_router_module, "get_request_context", lambda: RequestContext(headers=headers))
        return await call_next(request)

    @app.exception_handler(ApiBaseException)
    async def handle_api_error(request: Request, exc: ApiBaseException):
        return api_exception_response(request, exc)

    app.include_router(devotion_router_module.router, prefix="/devotion")
    app.include_router(journal_timeline_router_module.router, prefix="/journal")
    app.include_router(admin_devotion_router_module.router, prefix="/admin/devotions")
    app.include_router(schedule_router_module.router, prefix="/admin/schedule")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            built = World(session, client)
            built.reader = await built.add_reader()
            yield built
    finally:
        container.unwire()


@pytest.mark.asyncio
async def test_a_question_keeps_its_id_and_position_when_the_reader_switches_locale(world: World) -> None:
    await world.publish_devotion(DAY)

    english = await world.lesson(locale_code="en")
    chinese = await world.lesson(locale_code="zh-Hant-TW")

    assert [(question["position"], question["prompt"]) for question in english["questions"]] == [(1, "What is God saying?"), (2, "How will you respond?")]
    assert [(question["position"], question["prompt"]) for question in chinese["questions"]] == [(1, "神在說什麼？"), (2, "你要如何回應？")]
    assert _ids(chinese) == _ids(english)
    assert len(set(_ids(english))) == 2
    assert english["reflect"] == ["What is God saying?", "How will you respond?"]


@pytest.mark.asyncio
async def test_a_legacy_save_reads_back_in_order_and_links_each_answer_to_its_question(world: World) -> None:
    await world.publish_devotion(DAY)
    first_question, second_question = _ids(await world.lesson())

    saved = await world.save(["He is near", "I will call my sister"], body="Grateful")

    assert saved.status_code == 200, saved.text
    note = saved.json()
    assert (note["reflects"], note["body"]) == (["He is near", "I will call my sister"], "Grateful")
    assert note["answers"] == [{"questionId": first_question, "answer": "He is near"}, {"questionId": second_question, "answer": "I will call my sister"}]
    assert (await world.client.get(f"/devotion/notes/{DAY}")).json() == note
    assert (await world.lesson(locale_code="zh-Hant-TW"))["note"] == note

    resaved = (await world.save(["He is here", "I will listen"])).json()
    assert (resaved["id"], resaved["reflects"], resaved["body"]) == (note["id"], ["He is here", "I will listen"], None)
    assert [answer["questionId"] for answer in resaved["answers"]] == [first_question, second_question]


@pytest.mark.asyncio
async def test_answers_follow_their_questions_when_an_editor_reorders_them(world: World) -> None:
    await world.publish_devotion(DAY)
    first_question, second_question = _ids(await world.lesson())
    await world.save(["He is near", "I will call my sister"])

    await world.reorder(second_question, first_question)

    lesson = await world.lesson()
    assert [(question["id"], question["position"]) for question in lesson["questions"]] == [(second_question, 1), (first_question, 2)]
    assert lesson["reflect"] == ["How will you respond?", "What is God saying?"]
    assert lesson["note"]["reflects"] == ["I will call my sister", "He is near"]
    [record] = await world.journal()
    assert record["reflectPrompts"] == ["How will you respond?", "What is God saying?"]
    assert record["reflects"] == ["I will call my sister", "He is near"]
    [chinese_record] = await world.journal(locale_code="zh-Hant-TW")
    assert chinese_record["reflectPrompts"] == ["你要如何回應？", "神在說什麼？"]
    assert chinese_record["reflects"] == ["I will call my sister", "He is near"]


@pytest.mark.asyncio
async def test_a_devotion_scheduled_twice_keeps_one_response_per_date_and_reader(world: World) -> None:
    await world.publish_devotion(DAY, NEXT_WEEK)
    await world.save(["May 1", "May 1 again"], DAY)
    await world.save(["May 8", "May 8 again"], NEXT_WEEK)
    alice = world.reader

    world.reader = await world.add_reader()
    assert (await world.lesson(DAY))["note"] is None
    assert await world.journal() == []
    await world.save(["Bob", "Bob again"], NEXT_WEEK)

    world.reader = alice
    first, second = await world.lesson(DAY), await world.lesson(NEXT_WEEK)
    assert _ids(first) == _ids(second)
    assert first["note"]["reflects"] == ["May 1", "May 1 again"]
    assert second["note"]["reflects"] == ["May 8", "May 8 again"]
    assert [record["reflects"] for record in await world.journal()] == [["May 8", "May 8 again"], ["May 1", "May 1 again"]]
    assert [record["reflects"] for record in await world.journal(q="bob")] == []
    assert [record["reflects"] for record in await world.journal(q="may 1 AGAIN")] == [["May 1", "May 1 again"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("reflects", [["Only one"], ["One", "Two", "Three"], ["One", "  "], []])
async def test_a_legacy_save_that_does_not_match_the_questions_changes_nothing(world: World, reflects: list[str]) -> None:
    await world.publish_devotion(DAY)
    before = (await world.save(["He is near", "I will call my sister"])).json()

    rejected = await world.save(reflects)

    assert (rejected.status_code, rejected.json()["error_code"]) == (400, "LESSON_NOTE_REFLECTS_INCOMPLETE")
    assert (await world.lesson())["note"] == before


@pytest.mark.asyncio
async def test_a_response_without_a_scheduled_lesson_still_round_trips(world: World) -> None:
    saved = (await world.save(["Unprompted thought"])).json()

    assert (saved["reflects"], saved["answers"]) == (["Unprompted thought"], [])
    [record] = await world.journal(q="unprompted")
    assert (record["id"], record["reflects"], record["reflectPrompts"]) == (saved["id"], ["Unprompted thought"], None)


@pytest.mark.asyncio
async def test_replacing_todays_lesson_and_saving_again_leaves_only_the_new_questions_answered(world: World) -> None:
    await world.publish_devotion(DAY)
    await world.save(["Old one", "Old two"])
    replacement = await world.publish_devotion(prompts={code: ["Replacement"] for code in LOCALES})
    await world.edit("PUT", f"/schedule/{DAY}", {"devotion_id": replacement})
    [new_question] = _ids(await world.lesson())

    saved = (await world.save(["New"])).json()

    assert (saved["reflects"], saved["answers"]) == (["New"], [{"questionId": new_question, "answer": "New"}])


@pytest.mark.asyncio
async def test_a_legacy_prompt_list_edits_wording_in_place_and_drops_removed_questions(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    first_question, second_question = _ids(await world.lesson())

    await world.translate(devotion_id, {code: ["Reworded", "Second", "Third"] for code in LOCALES})
    grown = await world.lesson()
    assert _ids(grown)[:2] == [first_question, second_question]
    assert [question["prompt"] for question in grown["questions"]] == ["Reworded", "Second", "Third"]

    await world.translate(devotion_id, {"en": ["Only"]})
    assert (await world.lesson())["reflect"] == ["Only"]
    assert (await world.lesson(locale_code="zh-Hant-TW"))["reflect"] == ["Reworded", "Second", "Third"]

    await world.translate(devotion_id, {"zh-Hant-TW": ["唯一"], "zh-Hans-CN": ["唯一"]})
    assert _ids(await world.lesson(locale_code="zh-Hant-TW")) == [first_question]
    assert (await world.save(["One answer"])).status_code == 200


@pytest.mark.asyncio
async def test_removing_an_answered_prompt_keeps_the_readers_answer(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    await world.save(["He is near", "I will call my sister"])

    await world.translate(devotion_id, {code: ["Only"] for code in LOCALES})

    lesson = await world.lesson()
    assert lesson["reflect"] == ["Only"]
    assert lesson["note"]["reflects"] == ["He is near", "I will call my sister"]
    assert (await world.save(["Only answer"])).json()["reflects"] == ["Only answer"]


@pytest.mark.asyncio
async def test_a_devotion_with_saved_answers_cannot_be_deleted(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    unanswered = await world.publish_devotion()
    saved = (await world.save(["He is near", "I will call my sister"])).json()
    await world.edit("DELETE", f"/schedule/{DAY}")

    rejected = await world.client.delete(f"/admin/devotions/{devotion_id}")

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "DEVOTION_HAS_RESPONSES")
    assert (await world.client.get(f"/devotion/notes/{DAY}")).json() == saved
    assert (await world.client.delete(f"/admin/devotions/{unanswered}")).status_code == 204


@pytest.mark.asyncio
async def test_content_and_responses_written_before_normalization_stay_readable_and_writable(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    await world.save(["He is near", "I will call my sister"])
    # What the database holds right after the migration: JSONB only.
    await world.session.execute("DELETE FROM devotion.reflection_answers")
    await world.session.execute("DELETE FROM devotion.reflection_questions")

    lesson = await world.lesson()
    assert (lesson["reflect"], lesson["questions"]) == (["What is God saying?", "How will you respond?"], [])
    assert (lesson["note"]["reflects"], lesson["note"]["answers"]) == (["He is near", "I will call my sister"], [])
    [record] = await world.journal(q="my sister")
    assert (record["reflectPrompts"], record["reflects"]) == (["What is God saying?", "How will you respond?"], ["He is near", "I will call my sister"])
    assert (await world.save(["Only one"])).status_code == 400
    assert (await world.save(["Edited", "Again"])).json()["reflects"] == ["Edited", "Again"]

    # Saving one locale normalizes it; the others keep reading their stored prompts.
    await world.translate(devotion_id, {"en": ["What is God saying?", "How will you respond?"]})
    assert len((await world.lesson())["questions"]) == 2
    assert (await world.lesson(locale_code="zh-Hant-TW"))["reflect"] == ["神在說什麼？", "你要如何回應？"]


@pytest.mark.asyncio
async def test_guests_do_not_receive_questions(world: World) -> None:
    await world.publish_devotion(DAY)
    world.reader = None

    lesson = await world.lesson()

    assert lesson["locked"] == ["reflect", "apply", "pray", "note"]
    assert not {"questions", "reflect", "note"} & lesson.keys()


@pytest.mark.asyncio
async def test_private_answers_never_reach_the_request_log(world: World, caplog: pytest.LogCaptureFixture) -> None:
    await world.publish_devotion(DAY)
    with caplog.at_level("DEBUG"):
        await world.save(["Secret answer", "Second secret"], body="Secret note")
        await world.lesson()

    assert "/devotion/notes" in caplog.text
    assert "secret" not in caplog.text.lower()


@pytest.mark.asyncio
async def test_a_prompt_added_after_an_answered_one_was_removed_is_a_new_question(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    _, removed_question = _ids(await world.lesson())
    await world.save(["He is near", "I will call my sister"])
    await world.translate(devotion_id, {code: ["Only"] for code in LOCALES})

    await world.translate(devotion_id, {code: ["Only", "Unrelated"] for code in LOCALES})

    english, chinese = await world.lesson(), await world.lesson(locale_code="zh-Hant-TW")
    assert [question["prompt"] for question in english["questions"]] == ["Only", "Unrelated"]
    assert _ids(english) == _ids(chinese)
    assert removed_question not in _ids(english)
    assert removed_question in [answer["questionId"] for answer in english["note"]["answers"]]


@pytest.mark.asyncio
async def test_a_reader_answers_the_questions_shown_in_their_own_locale(world: World) -> None:
    devotion_id = await world.publish_devotion(DAY)
    # The legacy write is not held to publication rules, so a locale can still gain a question the others lack.
    await world.translate(devotion_id, {"zh-Hant-TW": ["一", "二", "三"]})
    questions = _ids(await world.lesson(locale_code="en"))

    english = await world.save(["One", "Two"])
    assert english.status_code == 200, english.text
    assert [answer["questionId"] for answer in english.json()["answers"]] == questions

    world.locale_code = "zh-Hant-TW"
    assert (await world.save(["一", "二"])).status_code == 400
    assert (await world.save(["一", "二", "三"])).status_code == 200
