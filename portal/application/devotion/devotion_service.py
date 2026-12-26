from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portal.application.bible.bible_service import BibleService
from portal.application.devotion.commands import (
    CreateDevotionCommand,
    DailyLessonScheduleQuery,
    DevotionPagesQuery,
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
from portal.domain.devotion.constants import DevotionErrorCode, DevotionStatus
from portal.domain.devotion.entities import AnonymousDailyLesson, DailyLesson, Devotion, EncounterStreak, LessonNote, Passage, ScheduledDailyLesson
from portal.domain.devotion.ports import DevotionRepositoryPort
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
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def get_devotion(self, devotion_id: UUID) -> DevotionDetailResult:
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

    @distributed_trace()
    async def update_devotion(self, devotion_id: UUID, command: UpdateDevotionCommand) -> DevotionDetailResult:
        await self._get_devotion_or_raise(devotion_id)
        await self._repository.update_devotion(devotion_id, command.passage_start.strip(), command.passage_end.strip())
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
        await self._get_devotion_or_raise(devotion_id)
        locale = await self._repository.resolve_locale(locale_code)
        if locale is None:
            raise NotFoundException(detail="System locale not found", error_code=DevotionErrorCode.LOCALE_NOT_FOUND, context={"locale_code": locale_code})
        await self._repository.upsert_translation(devotion_id, locale.id, command.reflect, command.apply, command.pray)
        devotion = await self._get_devotion_or_raise(devotion_id)
        for translation in devotion.translations:
            if translation.locale_id == locale.id:
                return DevotionTranslationResult.model_validate(translation, from_attributes=True)
        raise NotFoundException(detail="Devotion translation not found", error_code=DevotionErrorCode.TRANSLATION_NOT_FOUND)

    @distributed_trace()
    async def publish_devotion(self, devotion_id: UUID) -> DevotionDetailResult:
        await self._get_devotion_or_raise(devotion_id)
        active_locales = await self._repository.list_active_locales()
        translation_locale_ids = await self._repository.list_translation_locale_ids(devotion_id)
        missing_locales = [locale.code for locale in active_locales if locale.id not in translation_locale_ids]
        if missing_locales:
            raise ConflictErrorException(
                detail={
                    "message": "Devotion cannot be marked ready until every active locale has a translation",
                    "errorCode": DevotionErrorCode.TRANSLATIONS_INCOMPLETE,
                    "missingLocales": missing_locales,
                },
                error_code=DevotionErrorCode.TRANSLATIONS_INCOMPLETE,
            )
        await self._repository.update_devotion_status(devotion_id, DevotionStatus.READY)
        return self._to_detail_result(await self._get_devotion_or_raise(devotion_id))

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
        if lesson_date < self._now_provider().date():
            raise ConflictErrorException(
                detail="Daily lesson schedules for past dates cannot be changed",
                error_code=DevotionErrorCode.DAILY_LESSON_DATE_IN_PAST,
                context={"date": str(lesson_date)},
            )

    async def _get_ready_devotion_or_raise(self, devotion_id: UUID) -> Devotion:
        devotion = await self._get_devotion_or_raise(devotion_id)
        if devotion.status != DevotionStatus.READY:
            raise ConflictErrorException(
                detail="Only a ready Devotion can be scheduled", error_code=DevotionErrorCode.DEVOTION_NOT_READY, context={"devotion_id": str(devotion_id)}
            )
        return devotion

    @distributed_trace()
    async def schedule_daily_lesson(self, lesson_date: date, command: ScheduleDailyLessonCommand) -> DailyLessonScheduleResult:
        self._raise_if_past_daily_lesson_schedule_date(lesson_date)
        devotion_id = command.devotion_id
        await self._get_ready_devotion_or_raise(devotion_id)
        if not await self._repository.insert_daily_lesson_schedule(lesson_date, devotion_id):
            raise ConflictErrorException(
                detail="A Daily lesson is already scheduled for this date",
                error_code=DevotionErrorCode.DAILY_LESSON_DATE_ALREADY_SCHEDULED,
                context={"date": str(lesson_date)},
            )
        return self._to_daily_lesson_schedule_result(lesson_date, devotion_id)

    @distributed_trace()
    async def reschedule_daily_lesson(self, lesson_date: date, command: ScheduleDailyLessonCommand) -> DailyLessonScheduleResult:
        self._raise_if_past_daily_lesson_schedule_date(lesson_date)
        devotion_id = command.devotion_id
        await self._get_ready_devotion_or_raise(devotion_id)
        if await self._repository.update_daily_lesson_schedule(lesson_date, devotion_id) < 1:
            raise NotFoundException(
                detail="Daily lesson schedule not found", error_code=DevotionErrorCode.DAILY_LESSON_SCHEDULE_NOT_FOUND, context={"date": str(lesson_date)}
            )
        return self._to_daily_lesson_schedule_result(lesson_date, devotion_id)

    @distributed_trace()
    async def unschedule_daily_lesson(self, lesson_date: date) -> None:
        self._raise_if_past_daily_lesson_schedule_date(lesson_date)
        if await self._repository.delete_daily_lesson_schedule(lesson_date) < 1:
            raise NotFoundException(
                detail="Daily lesson schedule not found", error_code=DevotionErrorCode.DAILY_LESSON_SCHEDULE_NOT_FOUND, context={"date": str(lesson_date)}
            )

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
        note = await self._repository.get_lesson_note(end_user_id, note_date)
        if note is None:
            raise NotFoundException(
                detail="Daily devotion response not found for this date", error_code=DevotionErrorCode.LESSON_NOTE_NOT_FOUND, context={"date": str(note_date)}
            )
        return note

    @distributed_trace()
    async def upsert_lesson_note(
        self, *, auth_user_id: UUID, command: UpsertLessonNoteCommand, time_zone: str | None, locale_id: UUID | None = None
    ) -> LessonNote:
        current_local_date = self._current_local_date(time_zone)
        if command.date != current_local_date:
            raise BadRequestException(
                detail="Daily devotion response must be written for the caller's current local date", error_code=DevotionErrorCode.LESSON_NOTE_DATE_NOT_TODAY
            )
        question_ids = await self._repository.list_scheduled_question_ids(command.date, locale_id)
        expected_count = len(question_ids) or await self._repository.get_scheduled_reflect_count(command.date)
        cleaned_reflects = self._clean_required_reflects(command.reflects, expected_count)
        cleaned_body = self._clean_optional_body(command.body)
        end_user_id = await self._get_end_user_id(auth_user_id)
        return await self._repository.upsert_lesson_note(end_user_id, command.date, cleaned_body, cleaned_reflects, question_ids)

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
