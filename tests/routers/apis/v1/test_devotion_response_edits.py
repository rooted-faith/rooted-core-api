"""Same-day edits of one Reflection answer or the optional note (ROO-451, ADR 0020), through HTTP against real PostgreSQL."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest

from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture
from tests.routers.apis.v1.test_devotion_reflections import DAY, World, _ids
from tests.routers.apis.v1.test_devotion_reflections import world as world  # noqa: F401 - pytest fixture

UTC = {"X-Timezone": "UTC"}


async def edit_answer(world: World, question_id: str, answer: str | None, lesson_date=DAY, headers: dict | None = UTC) -> httpx.Response:
    return await world.client.put(f"/devotion/notes/{lesson_date}/answers/{question_id}", json={"answer": answer}, headers=headers)


async def edit_body(world: World, body: str | None, lesson_date=DAY, headers: dict | None = UTC) -> httpx.Response:
    return await world.client.put(f"/devotion/notes/{lesson_date}/body", json={"body": body}, headers=headers)


async def saved_response(world: World, lesson_date=DAY) -> dict:
    response = await world.client.get(f"/devotion/notes/{lesson_date}")
    assert response.status_code == 200, response.text
    return response.json()


async def answered_lesson(world: World, body: str | None = "Grateful") -> tuple[str, str, dict]:
    await world.publish_devotion(DAY)
    first_question, second_question = _ids(await world.lesson())
    saved = await world.save(["He is near", "I will call my sister"], body=body)
    assert saved.status_code == 200, saved.text
    return first_question, second_question, saved.json()


def _error(response: httpx.Response, status_code: int) -> str:
    assert response.status_code == status_code, response.text
    return response.json()["error_code"]


@pytest.mark.asyncio
async def test_editing_one_answer_leaves_the_other_answer_and_the_note_untouched(world: World) -> None:
    first_question, second_question, before = await answered_lesson(world)

    edited = await edit_answer(world, second_question, "  I will call my brother  ")

    assert edited.status_code == 200, edited.text
    note = edited.json()
    assert note["answers"] == [{"questionId": first_question, "answer": "He is near"}, {"questionId": second_question, "answer": "I will call my brother"}]
    assert (note["id"], note["createdAt"], note["body"], note["reflects"]) == (
        before["id"],
        before["createdAt"],
        "Grateful",
        ["He is near", "I will call my brother"],
    )
    assert await saved_response(world) == note
    assert (await world.lesson(locale_code="zh-Hant-TW"))["note"] == note


@pytest.mark.asyncio
async def test_journal_reads_the_edited_answer_in_every_locale(world: World) -> None:
    first_question, _, _ = await answered_lesson(world)

    assert (await edit_answer(world, first_question, "He is here")).status_code == 200

    [english] = await world.journal()
    assert english["reflectPrompts"] == ["What is God saying?", "How will you respond?"]
    assert english["reflects"] == ["He is here", "I will call my sister"]
    [chinese] = await world.journal(locale_code="zh-Hant-TW")
    assert chinese["reflectPrompts"] == ["神在說什麼？", "你要如何回應？"]
    assert chinese["reflects"] == ["He is here", "I will call my sister"]
    assert [record["reflects"] for record in await world.journal(q="HE IS HERE")] == [["He is here", "I will call my sister"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["", "   ", None])
async def test_a_blank_answer_is_rejected_and_changes_nothing(world: World, answer: str | None) -> None:
    first_question, _, before = await answered_lesson(world)

    assert _error(await edit_answer(world, first_question, answer), 400) == "LESSON_NOTE_REFLECTS_INCOMPLETE"
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_a_question_from_another_lesson_is_rejected_and_changes_nothing(world: World) -> None:
    other_date = DAY + timedelta(days=30)
    await world.publish_devotion(other_date)
    foreign_question = _ids(await world.lesson(other_date))[0]
    _, _, before = await answered_lesson(world)

    for question_id in (foreign_question, str(uuid4())):
        assert _error(await edit_answer(world, question_id, "Elsewhere"), 404) == "REFLECTION_QUESTION_NOT_IN_LESSON"
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_a_response_with_only_legacy_answers_keeps_every_answer(world: World) -> None:
    first_question, _, _ = await answered_lesson(world)
    # A response saved before its lesson had questions holds its answers in JSONB only.
    await world.session.execute("DELETE FROM devotion.reflection_answers")
    before = await saved_response(world)
    assert (before["reflects"], before["answers"]) == (["He is near", "I will call my sister"], [])

    assert _error(await edit_answer(world, first_question, "He is here"), 404) == "REFLECTION_ANSWER_NOT_FOUND"
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_the_note_can_be_added_replaced_and_cleared_without_touching_the_answers(world: World) -> None:
    _, _, before = await answered_lesson(world, body=None)

    added = await edit_body(world, "  First thought  ")
    assert added.status_code == 200, added.text
    assert (added.json()["body"], added.json()["answers"], added.json()["id"]) == ("First thought", before["answers"], before["id"])

    replaced = (await edit_body(world, "Second thought")).json()
    assert replaced["body"] == "Second thought"

    for cleared in ("   ", None):
        assert (await edit_body(world, "Again")).status_code == 200
        response = await edit_body(world, cleared)
        assert response.status_code == 200, response.text
        assert (response.json()["body"], response.json()["answers"]) == (None, before["answers"])
    assert await saved_response(world) == response.json()


@pytest.mark.asyncio
async def test_edits_need_an_existing_response_of_the_reader(world: World) -> None:
    await world.publish_devotion(DAY)
    first_question = _ids(await world.lesson())[0]

    assert _error(await edit_answer(world, first_question, "Too early"), 404) == "LESSON_NOTE_NOT_FOUND"
    assert _error(await edit_body(world, "Too early"), 404) == "LESSON_NOTE_NOT_FOUND"
    assert (await world.client.get(f"/devotion/notes/{DAY}")).status_code == 404


@pytest.mark.asyncio
async def test_a_reader_cannot_edit_another_readers_response(world: World) -> None:
    first_question, _, before = await answered_lesson(world)
    alice = world.reader

    world.reader = await world.add_reader()
    assert _error(await edit_answer(world, first_question, "Bob was here"), 404) == "LESSON_NOTE_NOT_FOUND"
    assert _error(await edit_body(world, "Bob was here"), 404) == "LESSON_NOTE_NOT_FOUND"

    world.reader = alice
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_guests_cannot_edit(world: World) -> None:
    first_question, _, before = await answered_lesson(world)
    alice = world.reader

    world.reader = None
    assert (await edit_answer(world, first_question, "Anonymous")).status_code == 401
    assert (await edit_body(world, "Anonymous")).status_code == 401

    world.reader = alice
    assert await saved_response(world) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("now", [datetime(2197, 5, 2, 0, 10, tzinfo=timezone.utc), datetime(2197, 5, 3, 12, tzinfo=timezone.utc)])
async def test_a_response_from_an_earlier_date_stays_read_only_even_before_the_grace_period_ends(world: World, now: datetime) -> None:
    first_question, _, before = await answered_lesson(world)

    world.now = now
    assert _error(await edit_answer(world, first_question, "Late"), 400) == "LESSON_NOTE_DATE_NOT_TODAY"
    assert _error(await edit_body(world, "Late"), 400) == "LESSON_NOTE_DATE_NOT_TODAY"
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_the_date_is_checked_in_the_readers_time_zone(world: World) -> None:
    first_question, _, _ = await answered_lesson(world)

    # 12:00 UTC on DAY is already the next day in Kiritimati (UTC+14).
    assert _error(await edit_answer(world, first_question, "Late", headers={"X-Timezone": "Pacific/Kiritimati"}), 400) == "LESSON_NOTE_DATE_NOT_TODAY"
    for headers in ({}, {"X-Timezone": "Mars/Olympus"}):
        assert _error(await edit_answer(world, first_question, "Late", headers=headers), 400) == "INVALID_TIME_ZONE"
        assert _error(await edit_body(world, "Late", headers=headers), 400) == "INVALID_TIME_ZONE"


@pytest.mark.asyncio
async def test_edits_leave_the_encounter_day_and_streak_unchanged(world: World) -> None:
    yesterday = DAY - timedelta(days=1)
    await world.publish_devotion(DAY)
    world.today = yesterday
    assert (await world.client.post("/devotion/encounters", json={"date": str(yesterday)}, headers=UTC)).status_code == 200
    first_question = _ids(await world.lesson())[0]
    assert (await world.save(["He is near", "I will call my sister"])).status_code == 200
    assert (await world.client.post("/devotion/encounters", json={"date": str(DAY)}, headers=UTC)).status_code == 200
    rhythm_before = (await world.client.get("/devotion/rhythm", params={"date": str(DAY)})).json()
    assert (rhythm_before["currentStreak"], rhythm_before["longestStreak"]) == (2, 2)

    assert (await edit_answer(world, first_question, "He is here")).status_code == 200
    assert (await edit_body(world, "Changed")).status_code == 200
    assert (await edit_body(world, None)).status_code == 200

    assert (await world.client.get("/devotion/rhythm", params={"date": str(DAY)})).json() == rhythm_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "body"),
    [("answers/{question}", {"answer": "Fine", "extra": True}), ("answers/{question}", {}), ("body", {"body": "Fine", "extra": True}), ("body", {})],
)
async def test_edit_requests_have_a_fixed_shape(world: World, path: str, body: dict) -> None:
    first_question, _, before = await answered_lesson(world)

    response = await world.client.put(f"/devotion/notes/{DAY}/{path.format(question=first_question)}", json=body, headers=UTC)

    assert response.status_code == 422, response.text
    assert await saved_response(world) == before


@pytest.mark.asyncio
async def test_edited_private_text_never_reaches_the_request_log(world: World, caplog: pytest.LogCaptureFixture) -> None:
    first_question, _, _ = await answered_lesson(world)
    with caplog.at_level("DEBUG"):
        await edit_answer(world, first_question, "Secret answer")
        await edit_body(world, "Secret note")

    assert "/devotion/notes" in caplog.text
    assert "secret" not in caplog.text.lower()
