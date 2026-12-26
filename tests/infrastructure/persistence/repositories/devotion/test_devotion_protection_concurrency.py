"""A content edit and a schedule write on the same Devotion, each on its own committed connection (ROO-455)."""

import asyncio
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from portal.application.devotion.commands import ScheduleDailyLessonCommand, UpdateDevotionCommand
from portal.application.devotion.devotion_service import DevotionService
from portal.domain.devotion.constants import DevotionErrorCode, DevotionStatus
from portal.exceptions.responses import ConflictErrorException
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.libs.database import Session
from tests.infrastructure.persistence.db import open_session_or_skip, skip_unless_reflection_questions

DAY = date(2194, 3, 1)


def _service(session: Session) -> DevotionService:
    return DevotionService(DevotionRepository(session), None, now_provider=lambda: datetime(2194, 3, 1, 12, tzinfo=timezone.utc))


@pytest.mark.asyncio
async def test_an_edit_waits_for_a_schedule_write_and_then_sees_the_protection() -> None:
    setup, scheduler, editor = [await open_session_or_skip() for _ in range(3)]
    devotion_id = uuid4()
    try:
        await skip_unless_reflection_questions(setup)
        await DevotionRepository(setup).insert_devotion(devotion_id, "JHN.3.16", "JHN.3.16")
        await DevotionRepository(setup).update_devotion_status(devotion_id, DevotionStatus.READY)
        await setup.commit()

        await _service(scheduler).schedule_daily_lesson(DAY, ScheduleDailyLessonCommand(devotion_id=devotion_id))
        edit = asyncio.create_task(_service(editor).update_devotion(devotion_id, UpdateDevotionCommand(passage_start="GEN.1.1", passage_end="GEN.1.1")))
        await asyncio.sleep(0.3)
        assert not edit.done()
        await scheduler.commit()

        with pytest.raises(ConflictErrorException) as error:
            await asyncio.wait_for(edit, timeout=5)
        assert error.value.error_code == DevotionErrorCode.DEVOTION_PROTECTED
        await editor.rollback()
    finally:
        await scheduler.rollback()
        await editor.rollback()
        await setup.execute("DELETE FROM devotion.daily_lesson_schedule WHERE devotion_id = $1", devotion_id)
        await setup.execute("DELETE FROM devotion.devotions WHERE id = $1", devotion_id)
        await setup.commit()
        for session in (setup, scheduler, editor):
            await session.close()
