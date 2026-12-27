"""Reflection question management and Devotion duplication through the mounted Admin API, on real PostgreSQL (ROO-449)."""

from collections.abc import AsyncIterator
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from dependency_injector import providers
from httpx import ASGITransport, AsyncClient, Response

from portal.application.devotion.devotion_service import DevotionService
from portal.apps import get_public_application
from portal.container import Container
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.database import Session
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture
from tests.infrastructure.persistence.db import skip_unless_reflection_questions
from tests.routers.apis.v1.test_app_support import ADMIN, _RecordingDb, _StubJwtProvider, _StubLocaleService, _StubPermissionChecker, _StubUserReadService

DEVOTIONS = "/admin/api/v1/content/devotions"
SCHEDULE = "/admin/api/v1/content/daily-lesson-schedule"
READ, CREATE, UPDATE, DELETE = (f"content:devotion:{action}" for action in ("read", "create", "update", "delete"))
LOCALES = ("en", "zh-Hant-TW", "zh-Hans-CN")
FAR_FUTURE = date(2197, 5, 1)


def prompts(text: str, locales: tuple[str, ...] = LOCALES) -> dict:
    return {"translations": [{"locale_code": code, "prompt": f"{text} ({code})"} for code in locales]}


def wording(*questions: tuple[str, str, tuple[str, ...]]) -> dict:
    """Body for PUT …/questions/wording: (question id, text, locales) per question."""
    return {"questions": [{"question_id": question_id, **prompts(text, locales)} for question_id, text, locales in questions]}


class Editor:
    def __init__(self, session: Session, client: AsyncClient, permissions: _StubPermissionChecker) -> None:
        self.session = session
        self.client = client
        self.permissions = permissions
        self.now = datetime.now(timezone.utc)

    async def call(self, method: str, path: str, body: dict | None = None) -> Response:
        return await self.client.request(method, f"{DEVOTIONS}{path}", json=body, headers=ADMIN)

    async def ok(self, method: str, path: str, body: dict | None = None) -> dict:
        response = await self.call(method, path, body)
        assert response.status_code in {200, 201}, response.text
        return response.json()

    async def create(self) -> dict:
        return await self.ok("POST", "", {"passage_start": "JHN.3.16", "passage_end": "JHN.3.18"})

    async def translate(self, devotion_id: str, locales: tuple[str, ...] = LOCALES) -> None:
        for code in locales:
            await self.ok("PUT", f"/{devotion_id}/translations/{code}", {"apply": f"Apply ({code})", "pray": f"Pray ({code})"})

    async def complete(self) -> dict:
        """A Devotion with both default questions worded in every language, ready to publish."""
        devotion = await self.create()
        first, second = (question["id"] for question in devotion["questions"])
        await self.ok("PUT", f"/{devotion['id']}/questions/{first}", prompts("Who is God?"))
        await self.ok("PUT", f"/{devotion['id']}/questions/{second}", prompts("How will you respond?"))
        await self.translate(devotion["id"])
        return await self.ok("GET", f"/{devotion['id']}")

    async def publish(self) -> dict:
        devotion = await self.complete()
        return await self.ok("POST", f"/{devotion['id']}/publish")

    async def answer(self, question_id: str, lesson_date: date = FAR_FUTURE) -> UUID:
        auth_user_id = await self.session.fetchval(
            "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
        )
        reader = await self.session.fetchval(
            "INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id
        )
        note_id = await self.session.fetchval(
            "INSERT INTO devotion.lesson_notes (user_id, date, reflect_answers) VALUES ($1, $2, '[\"Private\"]') RETURNING id", reader, lesson_date
        )
        await self.session.fetchval(
            "INSERT INTO devotion.reflection_answers (lesson_note_id, question_id, answer) VALUES ($1, $2, 'Private') RETURNING id", note_id, UUID(question_id)
        )
        return note_id


def _summary(devotion: dict) -> list[tuple[int, list[tuple[str, str]]]]:
    return [(question["position"], [(item["localeCode"], item["prompt"]) for item in question["translations"]]) for question in devotion["questions"]]


@pytest_asyncio.fixture
async def editor(rolled_back_db_session) -> AsyncIterator[Editor]:  # noqa: F811 - pytest fixture
    session = rolled_back_db_session
    await skip_unless_reflection_questions(session)
    if {locale.code for locale in await DevotionRepository(session).list_active_locales()} != set(LOCALES):
        pytest.skip("The three launch locales are not seeded")
    permissions = _StubPermissionChecker()
    permissions.granted.update({READ, CREATE, UPDATE, DELETE})
    container = Container()
    container.db_session.override(providers.Callable(_RecordingDb()))
    container.core.request_session.override(providers.Object(session))
    container.locale_service.override(providers.Object(_StubLocaleService()))
    container.jwt_provider.override(providers.Object(_StubJwtProvider()))
    container.user_read_service.override(providers.Object(_StubUserReadService()))
    container.permission_checker.override(providers.Object(permissions))
    container.devotion_service.override(providers.Object(DevotionService(DevotionRepository(session), None, now_provider=lambda: built.now)))
    async with AsyncClient(transport=ASGITransport(app=get_public_application(container)), base_url="http://testserver") as client:
        built = Editor(session, client, permissions)
        yield built


@pytest.mark.asyncio
async def test_a_new_devotion_starts_with_two_blank_questions(editor: Editor) -> None:
    devotion = await editor.create()

    assert [(question["position"], question["translations"]) for question in devotion["questions"]] == [(1, []), (2, [])]
    assert len({question["id"] for question in devotion["questions"]}) == 2
    assert (await editor.ok("GET", f"/{devotion['id']}"))["questions"] == devotion["questions"]


@pytest.mark.asyncio
async def test_editors_add_word_reorder_and_remove_questions_while_ids_stay_stable(editor: Editor) -> None:
    devotion = await editor.create()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])

    worded = await editor.ok("PUT", f"/{devotion_id}/questions/{first}", prompts("Who is God?", ("en", "zh-Hant-TW")))
    added = await editor.call("POST", f"/{devotion_id}/questions", prompts("What will you do?", ("en",)))
    assert added.status_code == 201, added.text
    third = added.json()["questions"][2]["id"]
    assert worded["questions"][0]["translations"] == [
        {"localeId": worded["questions"][0]["translations"][0]["localeId"], "localeCode": "en", "prompt": "Who is God? (en)"},
        {"localeId": worded["questions"][0]["translations"][1]["localeId"], "localeCode": "zh-Hant-TW", "prompt": "Who is God? (zh-Hant-TW)"},
    ]

    reordered = await editor.ok("PUT", f"/{devotion_id}/questions/order", {"question_ids": [third, first, second]})
    assert [(question["id"], question["position"]) for question in reordered["questions"]] == [(third, 1), (first, 2), (second, 3)]

    rejected = await editor.call("POST", f"/{devotion_id}/questions", prompts("Fourth"))
    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "QUESTION_COUNT_OUT_OF_RANGE")

    rewritten = await editor.ok("PUT", f"/{devotion_id}/questions/{first}", prompts("Who is Jesus?", ("zh-Hans-CN",)))
    assert _summary(rewritten)[1] == (2, [("zh-Hans-CN", "Who is Jesus? (zh-Hans-CN)")])

    assert (await editor.call("DELETE", f"/{devotion_id}/questions/{third}")).status_code == 204
    after_delete = await editor.ok("GET", f"/{devotion_id}")
    assert [(question["id"], question["position"]) for question in after_delete["questions"]] == [(first, 1), (second, 2)]

    assert (await editor.call("DELETE", f"/{devotion_id}/questions/{second}")).status_code == 204
    last = await editor.call("DELETE", f"/{devotion_id}/questions/{first}")
    assert (last.status_code, last.json()["error_code"]) == (409, "QUESTION_COUNT_OUT_OF_RANGE")
    assert [question["id"] for question in (await editor.ok("GET", f"/{devotion_id}"))["questions"]] == [first]


@pytest.mark.asyncio
async def test_question_requests_that_do_not_match_the_devotion_are_rejected(editor: Editor) -> None:
    devotion = await editor.create()
    other = await editor.create()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])
    foreign = other["questions"][0]["id"]

    async def error(method: str, path: str, body: dict | None = None) -> tuple[int, str]:
        response = await editor.call(method, path, body)
        return response.status_code, response.json().get("error_code")

    assert await error("PUT", f"/{devotion_id}/questions/{foreign}", prompts("Hijack")) == (404, "QUESTION_NOT_FOUND")
    assert await error("DELETE", f"/{devotion_id}/questions/{foreign}") == (404, "QUESTION_NOT_FOUND")
    assert await error("PUT", f"/{devotion_id}/questions/order", {"question_ids": [second]}) == (400, "QUESTION_ORDER_MISMATCH")
    assert await error("PUT", f"/{devotion_id}/questions/order", {"question_ids": [second, foreign]}) == (400, "QUESTION_ORDER_MISMATCH")
    assert await error("PUT", f"/{devotion_id}/questions/order", {"question_ids": [second, second]}) == (400, "QUESTION_ORDER_MISMATCH")
    assert await error("PUT", f"/{devotion_id}/questions/{first}", {"translations": [{"locale_code": "xx", "prompt": "?"}]}) == (404, "LOCALE_NOT_FOUND")
    duplicate_locale = {"translations": [{"locale_code": "en", "prompt": "One"}, {"locale_code": "EN", "prompt": "Two"}]}
    assert await error("PUT", f"/{devotion_id}/questions/{first}", duplicate_locale) == (400, "DUPLICATE_PROMPT_LOCALE")
    assert (await editor.call("PUT", f"/{devotion_id}/questions/{first}", {"translations": [{"locale_code": "en", "prompt": "   "}]})).status_code == 422
    assert await error("POST", f"/{uuid4()}/questions", prompts("Nowhere")) == (404, "DEVOTION_NOT_FOUND")
    assert (await editor.ok("GET", f"/{devotion_id}"))["questions"] == devotion["questions"]


@pytest.mark.asyncio
async def test_publication_names_every_missing_translation_and_prompt(editor: Editor) -> None:
    devotion = await editor.create()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])
    await editor.ok("PUT", f"/{devotion_id}/questions/{first}", prompts("Who is God?"))
    await editor.ok("PUT", f"/{devotion_id}/questions/{second}", prompts("How will you respond?", ("zh-Hant-TW",)))
    await editor.translate(devotion_id, ("en", "zh-Hant-TW"))

    rejected = await editor.call("POST", f"/{devotion_id}/publish")

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")
    detail = rejected.json()["detail"]
    assert detail["missingLocales"] == ["zh-Hans-CN"]
    assert detail["questionCount"] == 2
    assert detail["missingPrompts"] == [{"questionId": second, "position": 2, "missingLocales": ["en", "zh-Hans-CN"]}]
    assert (await editor.ok("GET", f"/{devotion_id}"))["status"] == "draft"

    await editor.ok("PUT", f"/{devotion_id}/questions/{second}", prompts("How will you respond?"))
    await editor.translate(devotion_id, ("zh-Hans-CN",))
    assert (await editor.ok("POST", f"/{devotion_id}/publish"))["status"] == "ready"


@pytest.mark.asyncio
async def test_a_devotion_without_questions_cannot_be_published(editor: Editor) -> None:
    devotion = await editor.create()
    devotion_id = devotion["id"]
    for code in LOCALES:
        await editor.ok("PUT", f"/{devotion_id}/translations/{code}", {"reflect": [], "apply": "Apply", "pray": "Pray"})

    rejected = await editor.call("POST", f"/{devotion_id}/publish")

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "QUESTION_COUNT_OUT_OF_RANGE")
    assert (rejected.json()["detail"]["questionCount"], rejected.json()["detail"]["missingLocales"]) == (0, [])


@pytest.mark.asyncio
async def test_a_ready_devotion_only_accepts_question_edits_that_keep_it_complete(editor: Editor) -> None:
    devotion = await editor.publish()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])

    partial_add = await editor.call("POST", f"/{devotion_id}/questions", prompts("Third", ("en",)))
    assert (partial_add.status_code, partial_add.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")
    assert partial_add.json()["detail"]["missingPrompts"][0]["missingLocales"] == ["zh-Hant-TW", "zh-Hans-CN"]
    partial_edit = await editor.call("PUT", f"/{devotion_id}/questions/{first}", prompts("Reworded", ("en",)))
    assert (partial_edit.status_code, partial_edit.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")
    assert await editor.ok("GET", f"/{devotion_id}") == devotion

    third = (await editor.ok("POST", f"/{devotion_id}/questions", prompts("Third")))["questions"][2]["id"]
    reworded = await editor.ok("PUT", f"/{devotion_id}/questions/{first}", prompts("Reworded"))
    reordered = await editor.ok("PUT", f"/{devotion_id}/questions/order", {"question_ids": [second, third, first]})
    assert (await editor.call("DELETE", f"/{devotion_id}/questions/{third}")).status_code == 204

    after = await editor.ok("GET", f"/{devotion_id}")
    assert reworded["questions"][0]["translations"][0]["prompt"] == "Reworded (en)"
    assert [question["id"] for question in reordered["questions"]] == [second, third, first]
    assert ([question["id"] for question in after["questions"]], after["status"]) == ([second, first], "ready")


NEW_LOCALE = "zh-Hans-CN"
EARLIER_LOCALES = tuple(code for code in LOCALES if code != NEW_LOCALE)


async def _ready_before_a_locale_was_activated(editor: Editor, question_count: int, *, apply_and_pray: bool = True) -> tuple[dict, list[str]]:
    """A ready Devotion complete in the earlier locales; then NEW_LOCALE is activated and, by default, gets Apply and Pray."""
    await editor.session.execute("UPDATE public.system_locale SET is_active = false WHERE language_code = 'zh' AND script_code = 'Hans'")
    devotion = await editor.create()
    devotion_id = devotion["id"]
    if question_count == 3:
        await editor.ok("POST", f"/{devotion_id}/questions", prompts("Third", EARLIER_LOCALES))
    question_ids = [question["id"] for question in (await editor.ok("GET", f"/{devotion_id}"))["questions"]]
    for index, question_id in enumerate(question_ids, 1):
        await editor.ok("PUT", f"/{devotion_id}/questions/{question_id}", prompts(f"Q{index}", EARLIER_LOCALES))
    await editor.translate(devotion_id, EARLIER_LOCALES)
    await editor.ok("POST", f"/{devotion_id}/publish")
    await editor.session.execute("UPDATE public.system_locale SET is_active = true WHERE language_code = 'zh' AND script_code = 'Hans'")
    if apply_and_pray:
        await editor.translate(devotion_id, (NEW_LOCALE,))
    return await editor.ok("GET", f"/{devotion_id}"), question_ids


@pytest.mark.asyncio
@pytest.mark.parametrize("question_count", [2, 3])
async def test_a_ready_devotion_gains_a_newly_activated_locale_in_one_request(editor: Editor, question_count: int) -> None:
    devotion, question_ids = await _ready_before_a_locale_was_activated(editor, question_count)
    devotion_id = devotion["id"]
    note_id = await editor.answer(question_ids[0])

    one_at_a_time = await editor.call("PUT", f"/{devotion_id}/questions/{question_ids[0]}", prompts("Q1"))
    assert (one_at_a_time.status_code, one_at_a_time.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")

    saved = await editor.ok(
        "PUT", f"/{devotion_id}/questions/wording", wording(*((question_id, f"Q{index}", LOCALES) for index, question_id in enumerate(question_ids, 1)))
    )

    assert (saved["status"], [question["id"] for question in saved["questions"]]) == ("ready", question_ids)
    assert _summary(saved) == [(index, [(code, f"Q{index} ({code})") for code in LOCALES]) for index in range(1, question_count + 1)]
    assert await editor.ok("GET", f"/{devotion_id}") == saved
    assert await editor.session.fetchval("SELECT count(*) FROM devotion.reflection_answers WHERE lesson_note_id = $1", note_id) == 1


@pytest.mark.asyncio
async def test_a_wording_request_that_leaves_a_ready_devotion_incomplete_changes_nothing(editor: Editor) -> None:
    devotion, (first, second) = await _ready_before_a_locale_was_activated(editor, 2)
    devotion_id = devotion["id"]

    rejected = await editor.call("PUT", f"/{devotion_id}/questions/wording", wording((first, "New Q1", LOCALES), (second, "New Q2", EARLIER_LOCALES)))

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")
    detail = rejected.json()["detail"]
    assert (detail["missingLocales"], detail["questionCount"]) == ([], 2)
    assert detail["missingPrompts"] == [{"questionId": second, "position": 2, "missingLocales": [NEW_LOCALE]}]
    assert await editor.ok("GET", f"/{devotion_id}") == devotion


@pytest.mark.asyncio
async def test_a_wording_request_waits_for_apply_and_pray_in_the_new_locale(editor: Editor) -> None:
    devotion, (first, second) = await _ready_before_a_locale_was_activated(editor, 2, apply_and_pray=False)
    devotion_id = devotion["id"]

    rejected = await editor.call("PUT", f"/{devotion_id}/questions/wording", wording((first, "Q1", LOCALES), (second, "Q2", LOCALES)))

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "TRANSLATIONS_INCOMPLETE")
    assert (rejected.json()["detail"]["missingLocales"], rejected.json()["detail"]["missingPrompts"]) == ([NEW_LOCALE], [])
    assert await editor.ok("GET", f"/{devotion_id}") == devotion


@pytest.mark.asyncio
async def test_wording_several_questions_of_a_draft_leaves_the_unlisted_ones_alone(editor: Editor) -> None:
    devotion = await editor.create()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])
    third = (await editor.ok("POST", f"/{devotion_id}/questions", prompts("Third", ("en",))))["questions"][2]["id"]

    saved = await editor.ok("PUT", f"/{devotion_id}/questions/wording", wording((second, "Second", ("en",)), (first, "First", ("zh-Hant-TW",))))

    assert [question["id"] for question in saved["questions"]] == [first, second, third]
    assert _summary(saved) == [(1, [("zh-Hant-TW", "First (zh-Hant-TW)")]), (2, [("en", "Second (en)")]), (3, [("en", "Third (en)")])]


@pytest.mark.asyncio
async def test_a_wording_request_that_does_not_match_the_devotion_changes_nothing(editor: Editor) -> None:
    devotion = await editor.create()
    other = await editor.create()
    devotion_id = devotion["id"]
    first, second = (question["id"] for question in devotion["questions"])
    foreign = other["questions"][0]["id"]
    path = f"/{devotion_id}/questions/wording"

    async def error(body: dict) -> tuple[int, str | None]:
        response = await editor.call("PUT", path, body)
        return response.status_code, response.json().get("error_code")

    assert await error(wording((first, "Mine", LOCALES), (foreign, "Hijack", LOCALES))) == (404, "QUESTION_NOT_FOUND")
    assert await error(wording((first, "Once", LOCALES), (first, "Twice", LOCALES))) == (400, "DUPLICATE_QUESTION")
    bad_locale = wording((first, "Mine", LOCALES))
    bad_locale["questions"].append({"question_id": second, "translations": [{"locale_code": "xx", "prompt": "?"}]})
    assert await error(bad_locale) == (404, "LOCALE_NOT_FOUND")
    duplicate_locale = {
        "questions": [{"question_id": second, "translations": [{"locale_code": "en", "prompt": "One"}, {"locale_code": "EN", "prompt": "Two"}]}]
    }
    assert await error(duplicate_locale) == (400, "DUPLICATE_PROMPT_LOCALE")
    assert (await editor.call("PUT", path, {"questions": []})).status_code == 422
    assert (await editor.call("PUT", f"/{uuid4()}/questions/wording", wording((first, "Nowhere", LOCALES)))).status_code == 404
    assert (await editor.ok("GET", f"/{devotion_id}"))["questions"] == devotion["questions"]


@pytest.mark.asyncio
async def test_saving_apply_and_pray_leaves_the_questions_alone(editor: Editor) -> None:
    devotion = await editor.complete()

    saved = await editor.ok("PUT", f"/{devotion['id']}/translations/en", {"apply": "New apply", "pray": "New pray"})

    assert (saved["apply"], saved["pray"], saved["reflect"]) == ("New apply", "New pray", ["Who is God? (en)", "How will you respond? (en)"])
    assert (await editor.ok("GET", f"/{devotion['id']}"))["questions"] == devotion["questions"]


@pytest.mark.asyncio
async def test_an_answered_question_cannot_be_removed(editor: Editor) -> None:
    devotion = await editor.publish()
    first, second = (question["id"] for question in devotion["questions"])
    await editor.answer(second)

    rejected = await editor.call("DELETE", f"/{devotion['id']}/questions/{second}")

    assert (rejected.status_code, rejected.json()["error_code"]) == (409, "QUESTION_HAS_ANSWERS")
    assert [question["id"] for question in (await editor.ok("GET", f"/{devotion['id']}"))["questions"]] == [first, second]


@pytest.mark.asyncio
async def test_a_duplicate_is_an_independent_unscheduled_draft_without_reader_data(editor: Editor) -> None:
    source = await editor.publish()
    source_id = source["id"]
    reordered = await editor.ok("PUT", f"/{source_id}/questions/order", {"question_ids": [question["id"] for question in reversed(source["questions"])]})
    assert (await editor.client.post(f"{SCHEDULE}/{FAR_FUTURE}", json={"devotion_id": source_id}, headers=ADMIN)).status_code == 201
    note_id = await editor.answer(reordered["questions"][0]["id"])

    response = await editor.call("POST", f"/{source_id}/duplicate")

    assert response.status_code == 201, response.text
    copy = response.json()
    copy_question_ids = {question["id"] for question in copy["questions"]}
    assert copy["id"] != source_id
    assert copy_question_ids.isdisjoint(question["id"] for question in source["questions"])
    assert len(copy_question_ids) == 2
    assert (copy["status"], copy["passageStart"], copy["passageEnd"]) == ("draft", "JHN.3.16", "JHN.3.18")
    assert _summary(copy) == _summary(reordered)
    assert copy["translations"] == reordered["translations"]
    assert [translation["reflect"] for translation in copy["translations"]][0] == ["How will you respond? (en)", "Who is God? (en)"]

    schedule = (await editor.client.get(SCHEDULE, params={"from": str(FAR_FUTURE), "to": str(FAR_FUTURE)}, headers=ADMIN)).json()
    assert schedule["items"] == [{"date": str(FAR_FUTURE), "devotionId": source_id}]
    copied_answers = await editor.session.fetchval(
        "SELECT count(*) FROM devotion.reflection_answers WHERE question_id = ANY($1::uuid[])", [UUID(question_id) for question_id in copy_question_ids]
    )
    assert copied_answers == 0
    assert await editor.session.fetchval("SELECT count(*) FROM devotion.reflection_answers WHERE lesson_note_id = $1", note_id) == 1

    copy_first = copy["questions"][0]["id"]
    await editor.ok("PUT", f"/{copy['id']}/questions/{copy_first}", prompts("Only in the copy"))
    await editor.ok("PUT", f"/{copy['id']}/translations/en", {"apply": "Copy apply", "pray": "Copy pray"})
    assert (await editor.call("DELETE", f"/{copy['id']}/questions/{copy['questions'][1]['id']}")).status_code == 204
    assert await editor.ok("GET", f"/{source_id}") == reordered
    assert (await editor.call("DELETE", f"/{copy['id']}")).status_code == 204
    assert await editor.ok("GET", f"/{source_id}") == reordered


@pytest.mark.asyncio
async def test_question_management_and_duplication_need_their_permissions(editor: Editor) -> None:
    devotion = await editor.create()
    devotion_id = devotion["id"]
    first = devotion["questions"][0]["id"]
    writes = [
        ("POST", f"/{devotion_id}/questions", prompts("Third"), UPDATE),
        ("PUT", f"/{devotion_id}/questions/{first}", prompts("Reworded"), UPDATE),
        ("PUT", f"/{devotion_id}/questions/wording", wording((first, "Reworded", LOCALES)), UPDATE),
        ("PUT", f"/{devotion_id}/questions/order", {"question_ids": [question["id"] for question in devotion["questions"]]}, UPDATE),
        ("DELETE", f"/{devotion_id}/questions/{first}", None, UPDATE),
        ("POST", f"/{devotion_id}/duplicate", None, CREATE),
    ]
    devotion_count = await editor.session.fetchval("SELECT count(*) FROM devotion.devotions")

    for method, path, body, _ in writes:
        assert (await editor.client.request(method, f"{DEVOTIONS}{path}", json=body)).status_code == 401
    for method, path, body, needed in writes:
        editor.permissions.granted = {READ, CREATE, UPDATE, DELETE} - {needed}
        assert (await editor.call(method, path, body)).status_code == 403, (method, path)

    assert (await editor.ok("GET", f"/{devotion_id}"))["questions"] == devotion["questions"]
    assert await editor.session.fetchval("SELECT count(*) FROM devotion.devotions") == devotion_count
