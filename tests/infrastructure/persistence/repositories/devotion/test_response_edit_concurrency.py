"""Concurrent same-day edits of one Daily devotion response, each on its own committed connection (ROO-451)."""

import asyncio
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest

from portal.application.devotion.devotion_service import DevotionService
from portal.domain.devotion.constants import DevotionStatus
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_reflection_questions
from tests.infrastructure.persistence.repositories.devotion.test_devotion_repository import _insert_end_user

DAY = date(2195, 3, 1)


def _service(session: Session) -> DevotionService:
    return DevotionService(DevotionRepository(session), EndUserRepository(session), now_provider=lambda: datetime(2195, 3, 1, 12, tzinfo=timezone.utc))


async def _seed(session: Session) -> tuple[UUID, UUID, UUID, list[UUID]]:
    repository = DevotionRepository(session)
    locale = await repository.resolve_locale("en")
    if locale is None:
        pytest.skip("Locale 'en' is not seeded")
    auth_user_id, end_user_id = await _insert_end_user(session)
    devotion_id = uuid4()
    await repository.insert_devotion(devotion_id, "JHN.3.16", "JHN.3.16")
    await repository.upsert_translation(devotion_id, locale.id, ["First?", "Second?"], "Apply", "Pray")
    await repository.update_devotion_status(devotion_id, DevotionStatus.READY)
    await repository.insert_daily_lesson_schedule(DAY, devotion_id)
    question_ids = await repository.list_scheduled_question_ids(DAY, locale.id)
    await repository.upsert_lesson_note(end_user_id, DAY, "Old note", ["Old one", "Old two"], question_ids)
    await session.commit()
    return auth_user_id, end_user_id, devotion_id, question_ids


@pytest.mark.asyncio
async def test_concurrent_edits_of_different_parts_keep_every_change() -> None:
    sessions = [await open_session_or_skip() for _ in range(4)]
    setup = sessions[0]
    seeded = None
    try:
        await skip_unless_reflection_questions(setup)
        seeded = await _seed(setup)
        auth_user_id, end_user_id, _, (first_question, second_question) = seeded
        edits = [
            lambda service: service.update_reflection_answer(
                auth_user_id=auth_user_id, note_date=DAY, question_id=first_question, answer="New one", time_zone="UTC"
            ),
            lambda service: service.update_reflection_answer(
                auth_user_id=auth_user_id, note_date=DAY, question_id=second_question, answer="New two", time_zone="UTC"
            ),
            lambda service: service.update_lesson_note_body(auth_user_id=auth_user_id, note_date=DAY, body="New note", time_zone="UTC"),
        ]

        async def run(session: Session, edit) -> None:
            await edit(_service(session))
            await session.commit()

        await asyncio.gather(*(run(session, edit) for session, edit in zip(sessions[1:], edits)))

        note = await DevotionRepository(setup).get_lesson_note(end_user_id, DAY)
        assert (note.body, [(answer.question_id, answer.answer) for answer in note.answers]) == (
            "New note",
            [(first_question, "New one"), (second_question, "New two")],
        )
        legacy_copy = await setup.fetchval("SELECT reflect_answers FROM devotion.lesson_notes WHERE user_id = $1 AND date = $2", end_user_id, DAY)
        assert legacy_copy == ["New one", "New two"]
    finally:
        if seeded is not None:
            auth_user_id, end_user_id, devotion_id, _ = seeded
            await setup.execute('DELETE FROM app."user" WHERE id = $1', end_user_id)
            await setup.execute('DELETE FROM auth."user" WHERE id = $1', auth_user_id)
            await setup.execute("DELETE FROM devotion.daily_lesson_schedule WHERE date = $1", DAY)
            await setup.execute("DELETE FROM devotion.devotions WHERE id = $1", devotion_id)
            await setup.commit()
        for session in sessions:
            await session.close()
