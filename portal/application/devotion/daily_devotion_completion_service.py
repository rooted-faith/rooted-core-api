"""
Complete a Daily devotion: save the private response and credit its Encounter day in one transaction (ADR 0020).
"""

from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from portal.application.devotion.commands import CompleteDailyDevotionCommand, ReflectionAnswerCommand
from portal.application.devotion.daily_lesson_start_service import DailyLessonStartService
from portal.application.devotion.results import DailyDevotionCompletionResult, EncounterResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.devotion.constants import DevotionErrorCode
from portal.domain.devotion.entities import EncounterStreak, LessonNote
from portal.domain.devotion.grace_period import parse_time_zone
from portal.domain.devotion.ports import DevotionRepositoryPort
from portal.domain.devotion.streak import count_streak
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException
from portal.libs.decorators.sentry_tracer import distributed_trace


class DailyDevotionCompletionService:
    def __init__(
        self,
        devotion_repository: DevotionRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        daily_lesson_start_service: DailyLessonStartService,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self._repository = devotion_repository
        self._end_user_repository = end_user_repository
        self._start_service = daily_lesson_start_service
        self._now_provider = now_provider

    @distributed_trace()
    async def complete(
        self, *, auth_user_id: UUID, command: CompleteDailyDevotionCommand, time_zone: str | None, locale_id: UUID | None
    ) -> DailyDevotionCompletionResult:
        """
        A date that already has both a response and an Encounter day is complete: the stored outcome is returned and nothing
        is written, whatever the request carries and however late it arrives.
        Everything that can refuse runs before the first write, because the request commits handled errors.
        """
        zone = parse_time_zone(time_zone)
        if zone is None:
            raise BadRequestException(detail="X-Timezone must be a valid IANA time zone", error_code=DevotionErrorCode.INVALID_TIME_ZONE)
        user_id = await self._get_end_user_id(auth_user_id)
        lesson_date = command.date
        if completed := await self._completed(user_id, lesson_date, zone):
            return completed

        eligibility = await self._start_service.decide_eligibility(user_id, lesson_date, zone)
        if not eligibility.eligible:
            raise BadRequestException(
                detail="This Daily devotion can no longer be completed",
                error_code=DevotionErrorCode.LESSON_COMPLETION_NOT_ELIGIBLE,
                context={"date": str(lesson_date)},
            )
        question_ids = await self._repository.list_scheduled_question_ids(lesson_date, locale_id)
        if not question_ids:
            raise NotFoundException(
                detail=f"No Daily lesson with Reflection questions is scheduled for {lesson_date}", error_code=DevotionErrorCode.DATE_NOT_SCHEDULED
            )
        reflects = _answers_in_question_order(command.answers, question_ids)
        body = (command.body or "").strip() or None

        await self._repository.lock_encounter_writes(user_id)
        # A concurrent completion may have finished while this one waited for the lock.
        if completed := await self._completed(user_id, lesson_date, zone):
            return completed
        note = await self._repository.upsert_lesson_note(user_id, lesson_date, body, reflects, question_ids)
        await self._repository.insert_encounter_day(user_id, lesson_date)
        await self._repository.save_encounter_streak(count_streak(user_id, await self._repository.list_encounter_dates(user_id)))
        return await self._result(user_id, note, zone, already_completed=False)

    async def _completed(self, user_id: UUID, lesson_date: date, zone: ZoneInfo) -> DailyDevotionCompletionResult | None:
        note = await self._repository.get_lesson_note(user_id, lesson_date)
        if note is None or not await self._repository.encounter_day_exists(user_id, lesson_date):
            return None
        return await self._result(user_id, note, zone, already_completed=True)

    async def _result(self, user_id: UUID, note: LessonNote, zone: ZoneInfo, *, already_completed: bool) -> DailyDevotionCompletionResult:
        streak = await self._repository.get_encounter_streak(user_id) or EncounterStreak(
            user_id=user_id, longest_streak=0, current_streak_length=0, last_encounter_date=None
        )
        reader_date = self._now_provider().astimezone(zone).date()
        current_streak = streak.current_streak_length if streak.last_encounter_date in {reader_date, reader_date - timedelta(days=1)} else 0
        previous = await self._repository.get_previous_encounter_date(user_id, note.date)
        encounter = EncounterResult(
            date=note.date,
            current_streak=current_streak,
            longest_streak=streak.longest_streak,
            welcome_back=previous is not None and previous < note.date - timedelta(days=1),
        )
        return DailyDevotionCompletionResult(note=note, encounter=encounter, already_completed=already_completed)

    async def _get_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id


def _answers_in_question_order(answers: Sequence[ReflectionAnswerCommand], question_ids: Sequence[UUID]) -> list[str]:
    """One non-blank answer per scheduled question, in question order. Duplicate or unrelated questions are refused first."""
    by_question: dict[UUID, str] = {}
    for answer in answers:
        if answer.question_id in by_question or answer.question_id not in question_ids:
            raise BadRequestException(
                detail="Answers must name each of the lesson's Reflection questions exactly once", error_code=DevotionErrorCode.REFLECTION_ANSWERS_MISMATCH
            )
        by_question[answer.question_id] = (answer.answer or "").strip()
    if not all(by_question.get(question_id) for question_id in question_ids):
        raise BadRequestException(
            detail="All reflection answers must be filled in before completing", error_code=DevotionErrorCode.LESSON_NOTE_REFLECTS_INCOMPLETE
        )
    return [by_question[question_id] for question_id in question_ids]
