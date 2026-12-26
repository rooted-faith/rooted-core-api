"""Database rules that protect Reflection questions and answers from wrong associations (ROO-447)."""

import asyncio
from datetime import date
from uuid import UUID, uuid4

import asyncpg
import pytest

from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_reflection_questions
from tests.infrastructure.persistence.repositories.devotion.test_devotion_repository import _insert_end_user

DAY = date(2196, 1, 1)
INSERT_ANSWER = "INSERT INTO devotion.reflection_answers (lesson_note_id, question_id, answer) VALUES ($1, $2, 'Private') RETURNING id"
INSERT_QUESTION = "INSERT INTO devotion.reflection_questions (devotion_id, position) VALUES ($1, $2) RETURNING id"


async def _devotion(session: Session) -> UUID:
    return await session.fetchval("INSERT INTO devotion.devotions (passage_start, passage_end) VALUES ('JHN.3.16', 'JHN.3.16') RETURNING id")


async def _note(session: Session) -> UUID:
    _, end_user_id = await _insert_end_user(session)
    return await session.fetchval("INSERT INTO devotion.lesson_notes (user_id, date) VALUES ($1, $2) RETURNING id", end_user_id, DAY)


@pytest.mark.asyncio
async def test_a_question_is_answered_once_per_response(db_session) -> None:
    await skip_unless_reflection_questions(db_session)
    question_id = await db_session.fetchval(INSERT_QUESTION, await _devotion(db_session), 1)
    first, second = await _note(db_session), await _note(db_session)
    await db_session.fetchval(INSERT_ANSWER, first, question_id)
    await db_session.fetchval(INSERT_ANSWER, second, question_id)

    with pytest.raises(asyncpg.UniqueViolationError):
        await db_session.fetchval(INSERT_ANSWER, first, question_id)


@pytest.mark.asyncio
async def test_an_answer_needs_an_existing_question(db_session) -> None:
    await skip_unless_reflection_questions(db_session)
    note_id = await _note(db_session)

    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db_session.fetchval(INSERT_ANSWER, note_id, uuid4())


@pytest.mark.asyncio
async def test_an_answered_question_cannot_be_erased_with_its_devotion(db_session) -> None:
    await skip_unless_reflection_questions(db_session)
    devotion_id = await _devotion(db_session)
    await db_session.fetchval(INSERT_ANSWER, await _note(db_session), await db_session.fetchval(INSERT_QUESTION, devotion_id, 1))

    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db_session.execute("DELETE FROM devotion.devotions WHERE id = $1", devotion_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("position", "error"), [(1, asyncpg.UniqueViolationError), (0, asyncpg.CheckViolationError)])
async def test_positions_are_positive_and_unique_within_a_devotion(db_session, position: int, error: type[Exception]) -> None:
    await skip_unless_reflection_questions(db_session)
    devotion_id = await _devotion(db_session)
    await db_session.fetchval(INSERT_QUESTION, devotion_id, 1)
    await db_session.fetchval(INSERT_QUESTION, await _devotion(db_session), 1)

    with pytest.raises(error):
        await db_session.fetchval(INSERT_QUESTION, devotion_id, position)


@pytest.mark.asyncio
async def test_deleting_an_end_user_removes_their_answers_and_keeps_the_question(db_session) -> None:
    await skip_unless_reflection_questions(db_session)
    question_id = await db_session.fetchval(INSERT_QUESTION, await _devotion(db_session), 1)
    note_id = await _note(db_session)
    await db_session.fetchval(INSERT_ANSWER, note_id, question_id)

    await db_session.execute('DELETE FROM app."user" WHERE id = (SELECT user_id FROM devotion.lesson_notes WHERE id = $1)', note_id)

    assert await db_session.fetchval("SELECT count(*) FROM devotion.reflection_answers WHERE question_id = $1", question_id) == 0
    assert await db_session.fetchval("SELECT id FROM devotion.reflection_questions WHERE id = $1", question_id) == question_id


@pytest.mark.asyncio
async def test_locales_saved_at_the_same_time_share_the_same_questions() -> None:
    sessions = [await open_session_or_skip() for _ in range(3)]
    devotion_id = None
    try:
        await skip_unless_reflection_questions(sessions[0])
        devotion_id = await _devotion(sessions[0])
        await sessions[0].commit()
        locales = await DevotionRepository(sessions[0]).list_active_locales()

        async def save(session: Session, locale_id: UUID) -> None:
            await DevotionRepository(session).upsert_translation(devotion_id, locale_id, ["One", "Two"], "Apply", "Pray")
            await session.commit()

        await asyncio.gather(*(save(session, locale.id) for session, locale in zip(sessions, locales)))

        assert await sessions[0].fetchval("SELECT count(*) FROM devotion.reflection_questions WHERE devotion_id = $1", devotion_id) == 2
    finally:
        if devotion_id is not None:
            await sessions[0].execute("DELETE FROM devotion.devotions WHERE id = $1", devotion_id)
            await sessions[0].commit()
        for session in sessions:
            await session.close()
