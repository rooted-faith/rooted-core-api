from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import NoReturn
from uuid import UUID, uuid4, uuid7
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portal.application.bible.bible_service import BibleService
from portal.application.devotion.commands import (
    CreateDevotionCommand,
    DailyLessonScheduleQuery,
    DevotionPagesQuery,
    ReflectionPromptCommand,
    ReorderReflectionQuestionsCommand,
    RewordReflectionQuestionsCommand,
    SaveReflectionQuestionCommand,
    ScheduleDailyLessonCommand,
    UpdateDevotionCommand,
    UpsertDevotionTranslationCommand,
    UpsertLessonNoteCommand,
)
from portal.application.devotion.results import (
    DailyLessonScheduleRangeResult,
    DailyLessonScheduleResult,
    DevotionDetailResult,
    DevotionPageResult,
    DevotionTranslationResult,
    EncounterResult,
    RhythmResult,
)
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.bible.entities import BibleVerse
from portal.domain.devotion.constants import DEFAULT_REFLECTION_QUESTIONS, MAX_REFLECTION_QUESTIONS, MIN_REFLECTION_QUESTIONS, DevotionErrorCode, DevotionStatus
from portal.domain.devotion.entities import (
    AnonymousDailyLesson,
    AuthoredReflectionQuestion,
    DailyLesson,
    Devotion,
    EncounterStreak,
    LessonNote,
    Passage,
    ReflectionPrompt,
    ScheduledDailyLesson,
)
from portal.domain.devotion.ports import DevotionRepositoryPort
from portal.domain.devotion.protection import last_protected_date
from portal.domain.devotion.publication import PublicationGaps, find_publication_gaps
from portal.exceptions.responses import BadRequestException, ConflictErrorException, NotFoundException, UnauthorizedException
from portal.libs.decorators.sentry_tracer import distributed_trace


class DevotionService:
    def __init__(
        self,
        devotion_repository: DevotionRepositoryPort,
        end_user_repository: EndUserRepositoryPort | None,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        bible_service: BibleService | None = None,
    ):
        self._repository = devotion_repository
        self._end_user_repository = end_user_repository
        self._now_provider = now_provider
        self._bible_service = bible_service

    @distributed_trace()
    async def get_daily_lesson(
        self, lesson_date: date, locale_id: UUID | None, locale_code: str | None, include_authored_sections: bool, auth_user_id: UUID | None = None
    ) -> AnonymousDailyLesson | DailyLesson:
        source = await self._repository.fetch_daily_lesson(lesson_date, locale_id, locale_code, include_authored_sections)
        if source is None:
            if not await self._repository.daily_lesson_exists(lesson_date):
                raise NotFoundException(detail=f"No Daily lesson scheduled for {lesson_date}", error_code=DevotionErrorCode.DATE_NOT_SCHEDULED)
            raise NotFoundException(detail="Devotion translation not found for the requested locale", error_code=DevotionErrorCode.TRANSLATION_NOT_FOUND)
        lesson = await self._read_cited_passage(source, include_authored_sections)
        if lesson is None:
            raise NotFoundException(
                detail="Bible passage not found for the requested locale",
                error_code=DevotionErrorCode.BIBLE_PASSAGE_NOT_FOUND,
                context={"locale_code": locale_code, "passage_start": source.passage_start, "passage_end": source.passage_end},
            )
        if isinstance(lesson, DailyLesson) and auth_user_id is not None:
            end_user_id = await self._get_end_user_id(auth_user_id)
            note = await self._repository.get_lesson_note(end_user_id, lesson_date)
            return lesson.model_copy(update={"note": note})
        return lesson

    async def _read_cited_passage(self, source: ScheduledDailyLesson, include_authored_sections: bool) -> AnonymousDailyLesson | DailyLesson | None:
        if self._bible_service is None or source.book_id is None:
            return None
        start_book, start_chapter, start_verse = _parse_passage_id(source.passage_start)
        end_book, end_chapter, end_verse = _parse_passage_id(source.passage_end)
        if start_book != end_book:
            return None

        chosen: list[tuple[int, BibleVerse]] = []
        book_name = None
        for chapter in range(start_chapter, end_chapter + 1):
            filled = await self._bible_service.get_chapter(source.book_id, chapter)
            book_name = filled.book_name
            chosen.extend((chapter, verse) for verse in filled.verses if _verse_is_cited(verse, chapter, start_chapter, start_verse, end_chapter, end_verse))
        if not chosen or book_name is None:
            return None

        first_chapter, first_verse = chosen[0]
        last_chapter, last_verse = chosen[-1]
        ref = f"{book_name} {first_chapter}:{first_verse.verse}"
        if (last_chapter, last_verse.verse) != (first_chapter, first_verse.verse):
            ref += f"–{last_chapter}:{last_verse.verse}"
        passage = Passage(start=source.passage_start, end=source.passage_end, ref=ref, verses=[verse for _, verse in chosen])
        if include_authored_sections:
            return DailyLesson(
                date=source.date, passage=passage, reflect=source.reflect or [], questions=source.questions, apply=source.apply or "", pray=source.pray or ""
            )
        return AnonymousDailyLesson(date=source.date, passage=passage)

    @staticmethod
    def _to_detail_result(devotion: Devotion) -> DevotionDetailResult:
        return DevotionDetailResult.model_validate(devotion, from_attributes=True)

    async def _get_devotion_or_raise(self, devotion_id: UUID) -> Devotion:
        devotion = await self._repository.get_devotion(devotion_id)
        if devotion is None:
            raise NotFoundException(detail="Devotion not found", error_code=DevotionErrorCode.DEVOTION_NOT_FOUND, context={"devotion_id": str(devotion_id)})
        return devotion

    @distributed_trace()
    async def create_devotion(self, command: CreateDevotionCommand) -> DevotionDetailResult:
        devotion_id = uuid4()
        await self._repository.insert_devotion(devotion_id, command.passage_start.strip(), command.passage_end.strip())
        for _ in range(DEFAULT_REFLECTION_QUESTIONS):
            await self._repository.append_reflection_question(devotion_id, uuid7(), [])
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def get_devotion(self, devotion_id: UUID) -> DevotionDetailResult:
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def update_devotion(self, devotion_id: UUID, command: UpdateDevotionCommand) -> DevotionDetailResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        passage_start, passage_end = command.passage_start.strip(), command.passage_end.strip()
        if (passage_start, passage_end) != (devotion.passage_start, devotion.passage_end):
            await self._raise_if_devotion_protected(devotion_id)
        await self._repository.update_devotion(devotion_id, passage_start, passage_end)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def delete_devotion(self, devotion_id: UUID) -> None:
        await self._get_devotion_or_raise(devotion_id)
        if await self._repository.is_devotion_scheduled(devotion_id):
            raise ConflictErrorException(
                detail="A scheduled Devotion cannot be deleted", error_code=DevotionErrorCode.DEVOTION_SCHEDULED, context={"devotion_id": str(devotion_id)}
            )
        if await self._repository.has_reflection_answers(devotion_id):
            raise ConflictErrorException(
                detail="A Devotion with saved Reflection answers cannot be deleted",
                error_code=DevotionErrorCode.DEVOTION_HAS_RESPONSES,
                context={"devotion_id": str(devotion_id)},
            )
        if await self._repository.delete_devotion(devotion_id) < 1:
            raise NotFoundException(detail="Devotion not found", error_code=DevotionErrorCode.DEVOTION_NOT_FOUND, context={"devotion_id": str(devotion_id)})

    @distributed_trace()
    async def upsert_devotion_translation(self, devotion_id: UUID, locale_code: str, command: UpsertDevotionTranslationCommand) -> DevotionTranslationResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        locale = await self._repository.resolve_locale(locale_code)
        if locale is None:
            raise NotFoundException(detail="System locale not found", error_code=DevotionErrorCode.LOCALE_NOT_FOUND, context={"locale_code": locale_code})
        reflect = command.reflect
        if reflect is not None and await self._is_devotion_protected(devotion_id):
            # Legacy clients send the prompts back with every Apply and Pray edit. The list does not name its questions, so it is never written again.
            saved_reflect = next((translation.reflect for translation in devotion.translations if translation.locale_id == locale.id), [])
            if reflect != saved_reflect:
                await self._raise_if_devotion_protected(devotion_id)
            reflect = None
        await self._repository.upsert_translation(devotion_id, locale.id, reflect, command.apply, command.pray)
        devotion = await self._get_devotion_or_raise(devotion_id)
        for translation in devotion.translations:
            if translation.locale_id == locale.id:
                return DevotionTranslationResult.model_validate(translation, from_attributes=True)
        raise NotFoundException(detail="Devotion translation not found", error_code=DevotionErrorCode.TRANSLATION_NOT_FOUND)

    @distributed_trace()
    async def publish_devotion(self, devotion_id: UUID) -> DevotionDetailResult:
        # Locked like question edits, so none can open a gap between this check and the status change.
        devotion = await self._lock_devotion_or_raise(devotion_id)
        gaps = find_publication_gaps(devotion, await self._repository.list_active_locales())
        self._raise_if_incomplete(gaps, "Devotion cannot be marked ready until it has one to three questions and every active locale is complete")
        await self._repository.update_devotion_status(devotion_id, DevotionStatus.READY)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @staticmethod
    def _raise_if_incomplete(gaps: PublicationGaps, message: str) -> None:
        if gaps.is_complete:
            return
        error_code = DevotionErrorCode.TRANSLATIONS_INCOMPLETE if gaps.question_count_in_range else DevotionErrorCode.QUESTION_COUNT_OUT_OF_RANGE
        raise ConflictErrorException(
            detail={
                "message": message,
                "errorCode": error_code,
                "questionCount": gaps.question_count,
                "missingLocales": gaps.missing_locales,
                "missingPrompts": [
                    {"questionId": str(item.question_id), "position": item.position, "missingLocales": item.missing_locales} for item in gaps.missing_prompts
                ],
            },
            error_code=error_code,
        )

    async def _raise_if_ready_and_incomplete(self, devotion: Devotion) -> None:
        if devotion.status != DevotionStatus.READY:
            return
        gaps = find_publication_gaps(devotion, await self._repository.list_active_locales())
        self._raise_if_incomplete(gaps, "A ready Devotion must keep one to three questions worded in every active locale")

    async def _lock_devotion_or_raise(self, devotion_id: UUID) -> Devotion:
        await self._repository.lock_devotion(devotion_id)
        return await self._get_devotion_or_raise(devotion_id)

    def _utc_today(self) -> date:
        return self._now_provider().astimezone(timezone.utc).date()

    async def _is_devotion_protected(self, devotion_id: UUID) -> bool:
        """Call with the Devotion locked, so it cannot be scheduled onto a protected date before the edit commits."""
        return await self._repository.is_devotion_scheduled_through(devotion_id, last_protected_date(self._utc_today()))

    async def _raise_if_devotion_protected(self, devotion_id: UUID) -> None:
        if await self._is_devotion_protected(devotion_id):
            raise ConflictErrorException(
                detail="The Scripture and Reflection questions of a past or upcoming Daily lesson cannot be changed; duplicate the Devotion to revise it",
                error_code=DevotionErrorCode.DEVOTION_PROTECTED,
                context={"devotion_id": str(devotion_id), "protected_through": str(last_protected_date(self._utc_today()))},
            )

    @staticmethod
    def _find_question_or_raise(devotion: Devotion, question_id: UUID) -> AuthoredReflectionQuestion:
        for question in devotion.questions:
            if question.id == question_id:
                return question
        raise NotFoundException(
            detail="Reflection question not found in this Devotion",
            error_code=DevotionErrorCode.QUESTION_NOT_FOUND,
            context={"devotion_id": str(devotion.id), "question_id": str(question_id)},
        )

    @staticmethod
    def _raise_question_count(detail: str, devotion: Devotion) -> NoReturn:
        raise ConflictErrorException(
            detail=detail,
            error_code=DevotionErrorCode.QUESTION_COUNT_OUT_OF_RANGE,
            context={"question_count": len(devotion.questions), "min": MIN_REFLECTION_QUESTIONS, "max": MAX_REFLECTION_QUESTIONS},
        )

    async def _resolve_prompts(self, translations: list[ReflectionPromptCommand]) -> list[ReflectionPrompt]:
        prompts: list[ReflectionPrompt] = []
        for item in translations:
            locale = await self._repository.resolve_locale(item.locale_code)
            if locale is None:
                raise NotFoundException(
                    detail="System locale not found", error_code=DevotionErrorCode.LOCALE_NOT_FOUND, context={"locale_code": item.locale_code}
                )
            if any(prompt.locale_id == locale.id for prompt in prompts):
                raise BadRequestException(
                    detail="Each locale may word a question only once",
                    error_code=DevotionErrorCode.DUPLICATE_PROMPT_LOCALE,
                    context={"locale_code": locale.code},
                )
            prompts.append(ReflectionPrompt(locale_id=locale.id, locale_code=locale.code, prompt=item.prompt.strip()))
        return prompts

    @distributed_trace()
    async def add_reflection_question(self, devotion_id: UUID, command: SaveReflectionQuestionCommand) -> DevotionDetailResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        prompts = await self._resolve_prompts(command.translations)
        await self._raise_if_devotion_protected(devotion_id)
        if len(devotion.questions) >= MAX_REFLECTION_QUESTIONS:
            self._raise_question_count("A Devotion has at most three Reflection questions", devotion)
        question = AuthoredReflectionQuestion(id=uuid7(), position=len(devotion.questions) + 1, translations=prompts)
        await self._raise_if_ready_and_incomplete(devotion.model_copy(update={"questions": [*devotion.questions, question]}))
        await self._repository.append_reflection_question(devotion_id, question.id, prompts)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def update_reflection_question(self, devotion_id: UUID, question_id: UUID, command: SaveReflectionQuestionCommand) -> DevotionDetailResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        self._find_question_or_raise(devotion, question_id)
        return await self._save_wording(devotion, {question_id: await self._resolve_prompts(command.translations)})

    @distributed_trace()
    async def reword_reflection_questions(self, devotion_id: UUID, command: RewordReflectionQuestionsCommand) -> DevotionDetailResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        wording: dict[UUID, list[ReflectionPrompt]] = {}
        for item in command.questions:
            self._find_question_or_raise(devotion, item.question_id)
            if item.question_id in wording:
                raise BadRequestException(
                    detail="Each question may be listed only once",
                    error_code=DevotionErrorCode.DUPLICATE_QUESTION,
                    context={"question_id": str(item.question_id)},
                )
            wording[item.question_id] = await self._resolve_prompts(item.translations)
        return await self._save_wording(devotion, wording)

    async def _save_wording(self, devotion: Devotion, wording: dict[UUID, list[ReflectionPrompt]]) -> DevotionDetailResult:
        """Every check runs against the final wording before the first write, so a refused request changes nothing."""
        if any(_prompt_texts(wording[question.id]) != _prompt_texts(question.translations) for question in devotion.questions if question.id in wording):
            await self._raise_if_devotion_protected(devotion.id)
        questions = [
            question.model_copy(update={"translations": wording[question.id]}) if question.id in wording else question for question in devotion.questions
        ]
        await self._raise_if_ready_and_incomplete(devotion.model_copy(update={"questions": questions}))
        for question_id, prompts in wording.items():
            await self._repository.replace_reflection_prompts(question_id, prompts)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion.id))

    @distributed_trace()
    async def reorder_reflection_questions(self, devotion_id: UUID, command: ReorderReflectionQuestionsCommand) -> DevotionDetailResult:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        current = [question.id for question in devotion.questions]
        if len(command.question_ids) != len(current) or set(command.question_ids) != set(current):
            raise BadRequestException(
                detail="The order must list every question of the Devotion exactly once",
                error_code=DevotionErrorCode.QUESTION_ORDER_MISMATCH,
                context={"question_ids": [str(question_id) for question_id in current]},
            )
        if command.question_ids != current:
            await self._raise_if_devotion_protected(devotion_id)
        await self._repository.reorder_reflection_questions(devotion_id, command.question_ids)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def delete_reflection_question(self, devotion_id: UUID, question_id: UUID) -> None:
        devotion = await self._lock_devotion_or_raise(devotion_id)
        self._find_question_or_raise(devotion, question_id)
        await self._raise_if_devotion_protected(devotion_id)
        if len(devotion.questions) <= MIN_REFLECTION_QUESTIONS:
            self._raise_question_count("A Devotion keeps at least one Reflection question", devotion)
        if await self._repository.question_has_answers(question_id):
            raise ConflictErrorException(
                detail="A Reflection question with saved answers cannot be removed",
                error_code=DevotionErrorCode.QUESTION_HAS_ANSWERS,
                context={"question_id": str(question_id)},
            )
        await self._raise_if_ready_and_incomplete(
            devotion.model_copy(update={"questions": [question for question in devotion.questions if question.id != question_id]})
        )
        await self._repository.delete_reflection_question(devotion_id, question_id)

    @distributed_trace()
    async def duplicate_devotion(self, devotion_id: UUID) -> DevotionDetailResult:
        """Copy authored content into a new unscheduled draft with new ids; schedules and readers' responses stay with the source."""
        source = await self._lock_devotion_or_raise(devotion_id)
        copy_id = uuid4()
        await self._repository.insert_devotion(copy_id, source.passage_start, source.passage_end)
        await self._repository.copy_translations(source.id, copy_id)
        for question in source.questions:
            await self._repository.append_reflection_question(copy_id, uuid7(), question.translations)
        return self._to_detail_result(await self._get_devotion_or_raise(copy_id))

    @distributed_trace()
    async def get_devotion_pages(self, query: DevotionPagesQuery) -> DevotionPageResult:
        missing_locale_id = None
        if query.missing_locale is not None:
            locale = await self._repository.resolve_locale(query.missing_locale)
            if locale is None:
                raise NotFoundException(
                    detail="System locale not found", error_code=DevotionErrorCode.LOCALE_NOT_FOUND, context={"locale_code": query.missing_locale}
                )
            missing_locale_id = locale.id
        items, total = await self._repository.fetch_devotion_pages(
            page=query.page, page_size=query.page_size, status=query.status, missing_locale_id=missing_locale_id
        )
        return DevotionPageResult(
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
            items=[DevotionDetailResult.model_validate(item, from_attributes=True) for item in items],
        )

    @staticmethod
    def _to_daily_lesson_schedule_result(lesson_date: date, devotion_id: UUID | None) -> DailyLessonScheduleResult:
        return DailyLessonScheduleResult(date=lesson_date, devotion_id=devotion_id)

    def _raise_if_past_daily_lesson_schedule_date(self, lesson_date: date) -> None:
        if lesson_date < self._utc_today():
            raise ConflictErrorException(
                detail="Daily lesson schedules for past dates cannot be changed",
                error_code=DevotionErrorCode.DAILY_LESSON_DATE_IN_PAST,
                context={"date": str(lesson_date)},
            )

    @staticmethod
    def _raise_daily_lesson_not_scheduled(lesson_date: date) -> NoReturn:
        raise NotFoundException(
            detail="Daily lesson schedule not found", error_code=DevotionErrorCode.DAILY_LESSON_SCHEDULE_NOT_FOUND, context={"date": str(lesson_date)}
        )

    async def _raise_unless_assignment_can_change(self, lesson_date: date) -> None:
        self._raise_if_past_daily_lesson_schedule_date(lesson_date)
        if lesson_date > last_protected_date(self._utc_today()):
            return
        # An empty protected date stops here too, so a Daily lesson scheduled after this check is never replaced or removed.
        if not await self._repository.daily_lesson_exists(lesson_date):
            self._raise_daily_lesson_not_scheduled(lesson_date)
        raise ConflictErrorException(
            detail="The Daily lessons of today and the next six days cannot be replaced or removed",
            error_code=DevotionErrorCode.DAILY_LESSON_DATE_PROTECTED,
            context={"date": str(lesson_date), "protected_through": str(last_protected_date(self._utc_today()))},
        )

    async def _lock_ready_devotion_or_raise(self, devotion_id: UUID) -> Devotion:
        # Locked like content edits, so none can land after its date becomes protected.
        devotion = await self._lock_devotion_or_raise(devotion_id)
        if devotion.status != DevotionStatus.READY:
            raise ConflictErrorException(
                detail="Only a ready Devotion can be scheduled", error_code=DevotionErrorCode.DEVOTION_NOT_READY, context={"devotion_id": str(devotion_id)}
            )
        return devotion

    @distributed_trace()
    async def schedule_daily_lesson(self, lesson_date: date, command: ScheduleDailyLessonCommand) -> DailyLessonScheduleResult:
        self._raise_if_past_daily_lesson_schedule_date(lesson_date)
        devotion_id = command.devotion_id
        await self._lock_ready_devotion_or_raise(devotion_id)
        if not await self._repository.insert_daily_lesson_schedule(lesson_date, devotion_id):
            raise ConflictErrorException(
                detail="A Daily lesson is already scheduled for this date",
                error_code=DevotionErrorCode.DAILY_LESSON_DATE_ALREADY_SCHEDULED,
                context={"date": str(lesson_date)},
            )
        return self._to_daily_lesson_schedule_result(lesson_date, devotion_id)

    @distributed_trace()
    async def reschedule_daily_lesson(self, lesson_date: date, command: ScheduleDailyLessonCommand) -> DailyLessonScheduleResult:
        await self._raise_unless_assignment_can_change(lesson_date)
        devotion_id = command.devotion_id
        await self._lock_ready_devotion_or_raise(devotion_id)
        if await self._repository.update_daily_lesson_schedule(lesson_date, devotion_id) < 1:
            self._raise_daily_lesson_not_scheduled(lesson_date)
        return self._to_daily_lesson_schedule_result(lesson_date, devotion_id)

    @distributed_trace()
    async def unschedule_daily_lesson(self, lesson_date: date) -> None:
        await self._raise_unless_assignment_can_change(lesson_date)
        if await self._repository.delete_daily_lesson_schedule(lesson_date) < 1:
            self._raise_daily_lesson_not_scheduled(lesson_date)

    @distributed_trace()
    async def get_daily_lesson_schedule(self, query: DailyLessonScheduleQuery) -> DailyLessonScheduleRangeResult:
        from_date = query.from_date
        to_date = query.to_date
        if from_date > to_date:
            raise BadRequestException(
                detail="The schedule range start must not be after its end", error_code=DevotionErrorCode.INVALID_DAILY_LESSON_SCHEDULE_RANGE
            )
        schedules = await self._repository.list_daily_lesson_schedules(from_date, to_date)
        devotion_ids_by_date = {schedule.date: schedule.devotion_id for schedule in schedules}
        items = []
        scheduled_through = None
        has_gap = False
        lesson_date = from_date
        while lesson_date <= to_date:
            devotion_id = devotion_ids_by_date.get(lesson_date)
            items.append(self._to_daily_lesson_schedule_result(lesson_date, devotion_id))
            if devotion_id is None:
                has_gap = True
            elif not has_gap:
                scheduled_through = lesson_date
            lesson_date += timedelta(days=1)
        return DailyLessonScheduleRangeResult(items=items, scheduled_through=scheduled_through)

    async def _get_end_user_id(self, auth_user_id: UUID) -> UUID:
        if self._end_user_repository is None:
            raise UnauthorizedException(detail="This service is not configured for End users")
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    @staticmethod
    def _clean_optional_body(body: str | None) -> str | None:
        if body is None:
            return None
        stripped = body.strip()
        return stripped or None

    @staticmethod
    def _clean_required_reflects(reflects: list[str | None], expected_count: int | None) -> list[str]:
        cleaned: list[str] = []
        for answer in reflects:
            stripped = (answer or "").strip()
            if not stripped:
                raise BadRequestException(
                    detail="All reflection answers must be filled in before saving", error_code=DevotionErrorCode.LESSON_NOTE_REFLECTS_INCOMPLETE
                )
            cleaned.append(stripped)
        if not cleaned or (expected_count is not None and expected_count > 0 and len(cleaned) != expected_count):
            raise BadRequestException(
                detail="All reflection answers must be filled in before saving", error_code=DevotionErrorCode.LESSON_NOTE_REFLECTS_INCOMPLETE
            )
        return cleaned

    @distributed_trace()
    async def get_lesson_note(self, *, auth_user_id: UUID, note_date: date) -> LessonNote:
        end_user_id = await self._get_end_user_id(auth_user_id)
        return self._lesson_note_or_raise(await self._repository.get_lesson_note(end_user_id, note_date), note_date)

    @distributed_trace()
    async def upsert_lesson_note(
        self, *, auth_user_id: UUID, command: UpsertLessonNoteCommand, time_zone: str | None, locale_id: UUID | None = None
    ) -> LessonNote:
        self._raise_unless_current_local_date(command.date, time_zone)
        question_ids = await self._repository.list_scheduled_question_ids(command.date, locale_id)
        expected_count = len(question_ids) or await self._repository.get_scheduled_reflect_count(command.date)
        cleaned_reflects = self._clean_required_reflects(command.reflects, expected_count)
        cleaned_body = self._clean_optional_body(command.body)
        end_user_id = await self._get_end_user_id(auth_user_id)
        return await self._repository.upsert_lesson_note(end_user_id, command.date, cleaned_body, cleaned_reflects, question_ids)

    @distributed_trace()
    async def update_reflection_answer(
        self, *, auth_user_id: UUID, note_date: date, question_id: UUID, answer: str | None, time_zone: str | None
    ) -> LessonNote:
        self._raise_unless_current_local_date(note_date, time_zone)
        cleaned_answer = (answer or "").strip()
        if not cleaned_answer:
            raise BadRequestException(detail="A Reflection answer must not be blank", error_code=DevotionErrorCode.LESSON_NOTE_REFLECTS_INCOMPLETE)
        end_user_id = await self._get_end_user_id(auth_user_id)
        if question_id not in await self._repository.list_scheduled_question_ids(note_date, locale_id=None):
            raise NotFoundException(
                detail="This Reflection question is not part of the date's Daily lesson",
                error_code=DevotionErrorCode.REFLECTION_QUESTION_NOT_IN_LESSON,
                context={"date": str(note_date), "question_id": str(question_id)},
            )
        note = self._lesson_note_or_raise(await self._repository.get_lesson_note(end_user_id, note_date), note_date)
        # Answers kept only in the legacy JSONB copy have no question to edit; replacing one would drop the others.
        if question_id not in {saved.question_id for saved in note.answers}:
            raise NotFoundException(
                detail="The response has no answer to this Reflection question",
                error_code=DevotionErrorCode.REFLECTION_ANSWER_NOT_FOUND,
                context={"date": str(note_date), "question_id": str(question_id)},
            )
        return self._lesson_note_or_raise(await self._repository.update_reflection_answer(end_user_id, note_date, question_id, cleaned_answer), note_date)

    @distributed_trace()
    async def update_lesson_note_body(self, *, auth_user_id: UUID, note_date: date, body: str | None, time_zone: str | None) -> LessonNote:
        self._raise_unless_current_local_date(note_date, time_zone)
        end_user_id = await self._get_end_user_id(auth_user_id)
        return self._lesson_note_or_raise(await self._repository.update_lesson_note_body(end_user_id, note_date, self._clean_optional_body(body)), note_date)

    def _raise_unless_current_local_date(self, note_date: date, time_zone: str | None) -> None:
        if note_date != self._current_local_date(time_zone):
            raise BadRequestException(
                detail="Daily devotion response must be written for the caller's current local date", error_code=DevotionErrorCode.LESSON_NOTE_DATE_NOT_TODAY
            )

    @staticmethod
    def _lesson_note_or_raise(note: LessonNote | None, note_date: date) -> LessonNote:
        if note is None:
            raise NotFoundException(
                detail="Daily devotion response not found for this date", error_code=DevotionErrorCode.LESSON_NOTE_NOT_FOUND, context={"date": str(note_date)}
            )
        return note

    def _current_local_date(self, time_zone: str | None) -> date:
        try:
            zone = ZoneInfo(time_zone) if time_zone else None
        except ZoneInfoNotFoundError, ValueError:
            zone = None
        if zone is None:
            raise BadRequestException(detail="X-Timezone must be a valid IANA time zone", error_code=DevotionErrorCode.INVALID_TIME_ZONE)
        return self._now_provider().astimezone(zone).date()

    @distributed_trace()
    async def record_encounter(self, *, auth_user_id: UUID, encounter_date: date, time_zone: str | None) -> EncounterResult:
        current_local_date = self._current_local_date(time_zone)
        if encounter_date != current_local_date:
            raise BadRequestException(
                detail="Encounter day must be recorded for the caller's current local date", error_code=DevotionErrorCode.ENCOUNTER_DATE_NOT_TODAY
            )
        end_user_id = await self._get_end_user_id(auth_user_id)
        # Takes turns with Daily devotion completion, which can credit an earlier day after this one.
        await self._repository.lock_encounter_writes(end_user_id)
        inserted = await self._repository.insert_encounter_day(end_user_id, encounter_date)
        streak = await self._repository.get_encounter_streak(end_user_id)
        welcome_back = bool(streak and streak.last_encounter_date and streak.last_encounter_date < encounter_date - timedelta(days=1))

        if inserted:
            previous_length = streak.current_streak_length if streak and streak.last_encounter_date == encounter_date - timedelta(days=1) else 0
            current_streak = previous_length + 1
            longest_streak = max(streak.longest_streak if streak else 0, current_streak)
            streak = EncounterStreak(
                user_id=end_user_id, longest_streak=longest_streak, current_streak_length=current_streak, last_encounter_date=encounter_date
            )
            await self._repository.save_encounter_streak(streak)

        if streak is None:
            streak = EncounterStreak(user_id=end_user_id, longest_streak=0, current_streak_length=0, last_encounter_date=None)
        current_streak = self._validated_current_streak(streak, encounter_date)
        return EncounterResult(date=encounter_date, current_streak=current_streak, longest_streak=streak.longest_streak, welcome_back=welcome_back)

    @distributed_trace()
    async def get_rhythm(self, *, auth_user_id: UUID, reader_date: date) -> RhythmResult:
        end_user_id = await self._get_end_user_id(auth_user_id)
        streak = await self._repository.get_encounter_streak(end_user_id)
        completed_dates = await self._repository.list_recent_encounter_dates(end_user_id, reader_date)
        if streak is None:
            return RhythmResult(current_streak=0, longest_streak=0, completed_dates=completed_dates)
        return RhythmResult(
            current_streak=self._validated_current_streak(streak, reader_date), longest_streak=streak.longest_streak, completed_dates=completed_dates
        )

    @staticmethod
    def _validated_current_streak(streak: EncounterStreak, reader_date: date) -> int:
        if streak.last_encounter_date in {reader_date, reader_date - timedelta(days=1)}:
            return streak.current_streak_length
        return 0


def _prompt_texts(prompts: list[ReflectionPrompt]) -> dict[UUID, str]:
    return {prompt.locale_id: prompt.prompt for prompt in prompts}


def _parse_passage_id(passage_id: str) -> tuple[str, int, int]:
    book_code, chapter, verse = passage_id.split(".", maxsplit=2)
    return book_code, int(chapter), int(verse)


def _verse_is_cited(verse: BibleVerse, chapter: int, start_chapter: int, start_verse: int, end_chapter: int, end_verse: int) -> bool:
    cited_start = start_verse if chapter == start_chapter else 1
    cited_end = end_verse if chapter == end_chapter else None
    verse_finish = verse.verse_end if verse.verse_end is not None else verse.verse
    if verse_finish < cited_start:
        return False
    return cited_end is None or verse.verse <= cited_end
