from collections.abc import Sequence
from datetime import date, timedelta
from uuid import UUID, uuid7

import sqlalchemy as sa

from portal.domain.devotion.constants import DevotionStatus
from portal.domain.devotion.entities import (
    AuthoredReflectionQuestion,
    DailyLessonSchedule,
    EncounterStreak,
    LessonNote,
    ReflectionAnswer,
    ReflectionPrompt,
    ReflectionQuestion,
    ScheduledDailyLesson,
)
from portal.domain.devotion.entities import Devotion as DevotionEntity
from portal.domain.devotion.entities import DevotionTranslation as DevotionTranslationEntity
from portal.domain.locale.entities import Locale
from portal.infrastructure.persistence.repositories.devotion.reflection_expressions import ordered_answers, ordered_prompts
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models import (
    AppUser,
    BibleBook,
    BibleVersion,
    Devotion,
    DevotionDailyLessonSchedule,
    DevotionTranslation,
    EncounterDay,
    ReflectionQuestionTranslation,
    SystemLocale,
)
from portal.models import EncounterStreak as EncounterStreakModel
from portal.models import LessonNote as LessonNoteModel
from portal.models import ReflectionAnswer as ReflectionAnswerModel
from portal.models import ReflectionQuestion as ReflectionQuestionModel


def _has_prompt(*conditions: sa.ColumnElement[bool]) -> sa.Exists:
    return sa.exists().where(ReflectionQuestionTranslation.question_id == ReflectionQuestionModel.id, *conditions)


def _is_authored() -> sa.ColumnElement[bool]:
    """A question left with no prompt but a reader's answer only keeps that answer; every other question is the Devotion's content."""
    return sa.or_(_has_prompt(), ~sa.exists().where(ReflectionAnswerModel.question_id == ReflectionQuestionModel.id))


def _locale_code() -> sa.ColumnElement[str]:
    return sa.func.concat_ws("-", SystemLocale.language_code, SystemLocale.script_code, SystemLocale.region_code)


class DevotionRepository:
    def __init__(self, session: Session):
        self._session = session

    async def daily_lesson_exists(self, lesson_date: date) -> bool:
        schedule_id = await self._session.select(DevotionDailyLessonSchedule.id).where(DevotionDailyLessonSchedule.date == lesson_date).fetchval()
        return schedule_id is not None

    async def insert_daily_lesson_schedule(self, lesson_date: date, devotion_id: UUID) -> bool:
        status = await (
            self._session.insert(DevotionDailyLessonSchedule)
            .values(date=lesson_date, devotion_id=devotion_id)
            .on_conflict_do_nothing(index_elements=["date"])
            .execute()
        )
        return status == "INSERT 0 1"

    async def update_daily_lesson_schedule(self, lesson_date: date, devotion_id: UUID) -> int:
        result = await (
            self._session.update(DevotionDailyLessonSchedule)
            .values(devotion_id=devotion_id, updated_at=sa.func.now())
            .where(DevotionDailyLessonSchedule.date == lesson_date)
            .execute()
        )
        return affected_rows(result)

    async def delete_daily_lesson_schedule(self, lesson_date: date) -> int:
        result = await self._session.delete(DevotionDailyLessonSchedule).where(DevotionDailyLessonSchedule.date == lesson_date).execute()
        return affected_rows(result)

    async def list_daily_lesson_schedules(self, from_date: date, to_date: date) -> list[DailyLessonSchedule]:
        schedules = await (
            self._session.select(DevotionDailyLessonSchedule.date, DevotionDailyLessonSchedule.devotion_id)
            .where(DevotionDailyLessonSchedule.date >= from_date)
            .where(DevotionDailyLessonSchedule.date <= to_date)
            .order_by(DevotionDailyLessonSchedule.date)
            .fetch(as_model=DailyLessonSchedule)
        )
        return schedules or []

    async def insert_encounter_day(self, user_id: UUID, encounter_date: date) -> bool:
        status = await (
            self._session.insert(EncounterDay).values(user_id=user_id, date=encounter_date).on_conflict_do_nothing(index_elements=["user_id", "date"]).execute()
        )
        return status == "INSERT 0 1"

    async def lock_encounter_writes(self, user_id: UUID) -> None:
        # execute() opens the transaction, so the lock lasts until the request commits. NO KEY UPDATE still lets rows that
        # reference the reader be inserted elsewhere.
        await self._session.execute(sa.select(AppUser.id).where(AppUser.id == user_id).with_for_update(key_share=True))

    async def encounter_day_exists(self, user_id: UUID, encounter_date: date) -> bool:
        encounter_id = await self._session.select(EncounterDay.id).where(EncounterDay.user_id == user_id).where(EncounterDay.date == encounter_date).fetchval()
        return encounter_id is not None

    async def get_previous_encounter_date(self, user_id: UUID, before: date) -> date | None:
        # fetchval and fetchvals return dates as ISO text.
        previous = (
            await self._session.select(sa.func.max(EncounterDay.date)).where(EncounterDay.user_id == user_id).where(EncounterDay.date < before).fetchval()
        )
        return date.fromisoformat(previous) if previous else None

    async def list_encounter_dates(self, user_id: UUID) -> list[date]:
        dates = await self._session.select(EncounterDay.date).where(EncounterDay.user_id == user_id).order_by(EncounterDay.date).fetchvals()
        return [date.fromisoformat(value) for value in dates]

    async def get_encounter_streak(self, user_id: UUID) -> EncounterStreak | None:
        return await (
            self._session.select(
                EncounterStreakModel.user_id,
                EncounterStreakModel.longest_streak,
                EncounterStreakModel.current_streak_length,
                EncounterStreakModel.last_encounter_date,
            )
            .where(EncounterStreakModel.user_id == user_id)
            .fetchrow(as_model=EncounterStreak)
        )

    async def save_encounter_streak(self, streak: EncounterStreak) -> None:
        await (
            self._session.insert(EncounterStreakModel)
            .values(**streak.model_dump())
            .on_conflict_do_update(
                index_elements=["user_id"],
                set_={
                    "longest_streak": sa.func.greatest(EncounterStreakModel.longest_streak, streak.longest_streak),
                    "current_streak_length": streak.current_streak_length,
                    "last_encounter_date": streak.last_encounter_date,
                    "updated_at": sa.func.now(),
                },
            )
            .execute()
        )

    async def list_recent_encounter_dates(self, user_id: UUID, through_date: date) -> list[date]:
        return await (
            self._session.select(EncounterDay.date)
            .where(EncounterDay.user_id == user_id)
            .where(EncounterDay.date >= through_date - timedelta(days=34))
            .where(EncounterDay.date <= through_date)
            .order_by(EncounterDay.date)
            .fetchvals()
        )

    async def get_lesson_note(self, user_id: UUID, note_date: date) -> LessonNote | None:
        note = await (
            self._session.select(
                LessonNoteModel.id,
                LessonNoteModel.date,
                LessonNoteModel.body,
                LessonNoteModel.reflect_answers.label("reflects"),
                LessonNoteModel.created_at,
                LessonNoteModel.updated_at,
            )
            .where(LessonNoteModel.user_id == user_id)
            .where(LessonNoteModel.date == note_date)
            .fetchrow(as_model=LessonNote)
        )
        if note is None:
            return None
        answers = await (
            self._session.select(ReflectionAnswerModel.question_id, ReflectionAnswerModel.answer)
            .join(ReflectionQuestionModel, ReflectionQuestionModel.id == ReflectionAnswerModel.question_id)
            .where(ReflectionAnswerModel.lesson_note_id == note.id)
            .order_by(ReflectionQuestionModel.position)
            .fetch(as_model=ReflectionAnswer)
        )
        if not answers:
            return note
        return note.model_copy(update={"answers": answers, "reflects": [item.answer for item in answers]})

    async def list_scheduled_question_ids(self, lesson_date: date, locale_id: UUID | None) -> list[UUID]:
        """Ordered questions of the date's ready lesson as shown in the locale, or in any locale when it has no prompts."""
        questions = await (
            self._session.select(ReflectionQuestionModel.id, _has_prompt(ReflectionQuestionTranslation.locale_id == locale_id).label("in_locale"))
            .join(DevotionDailyLessonSchedule, DevotionDailyLessonSchedule.devotion_id == ReflectionQuestionModel.devotion_id)
            .join(Devotion, Devotion.id == ReflectionQuestionModel.devotion_id)
            .where(DevotionDailyLessonSchedule.date == lesson_date)
            .where(Devotion.status == DevotionStatus.READY.value)
            .where(_has_prompt())
            .order_by(ReflectionQuestionModel.position)
            .fetch()
        )
        return [row["id"] for row in questions if row["in_locale"]] or [row["id"] for row in questions]

    async def get_scheduled_reflect_count(self, lesson_date: date) -> int | None:
        return await (
            self._session.select(sa.func.jsonb_array_length(DevotionTranslation.reflect))
            .join(Devotion, Devotion.id == DevotionTranslation.devotion_id)
            .join(DevotionDailyLessonSchedule, DevotionDailyLessonSchedule.devotion_id == Devotion.id)
            .where(DevotionDailyLessonSchedule.date == lesson_date)
            .where(Devotion.status == DevotionStatus.READY.value)
            .limit(1)
            .fetchval()
        )

    async def upsert_lesson_note(self, user_id: UUID, note_date: date, body: str | None, reflects: list[str], question_ids: Sequence[UUID]) -> LessonNote:
        """Replace the whole response; `reflects[n]` answers `question_ids[n]`. Pass no ids when the date has no questions."""
        await (
            self._session.insert(LessonNoteModel)
            .values(user_id=user_id, date=note_date, body=body, reflect_answers=reflects)
            .on_conflict_do_update(
                index_elements=["user_id", "date"],
                set_={
                    "body": sa.literal_column("excluded.body"),
                    "reflect_answers": sa.literal_column("excluded.reflect_answers"),
                    "updated_at": sa.func.now(),
                },
            )
            .execute()
        )
        # The upsert holds the row lock, so concurrent saves replace answers one after the other.
        await self._replace_answers(user_id, note_date, dict(zip(question_ids, reflects, strict=True)) if question_ids else {})
        saved = await self.get_lesson_note(user_id, note_date)
        if saved is None:
            raise RuntimeError(f"Upserted lesson_note for user={user_id} date={note_date} could not be read back")
        return saved

    async def _replace_answers(self, user_id: UUID, note_date: date, answers: dict[UUID, str]) -> None:
        note_id = await self._session.select(LessonNoteModel.id).where(LessonNoteModel.user_id == user_id).where(LessonNoteModel.date == note_date).fetchval()
        await (
            self._session.delete(ReflectionAnswerModel)
            .where(ReflectionAnswerModel.lesson_note_id == note_id)
            .where(ReflectionAnswerModel.question_id.not_in(list(answers)))
            .execute()
        )
        for question_id, answer in answers.items():
            await (
                self._session.insert(ReflectionAnswerModel)
                .values(lesson_note_id=note_id, question_id=question_id, answer=answer)
                .on_conflict_do_update(index_elements=["lesson_note_id", "question_id"], set_={"answer": answer, "updated_at": sa.func.now()})
                .execute()
            )

    async def update_reflection_answer(self, user_id: UUID, note_date: date, question_id: UUID, answer: str) -> LessonNote | None:
        """Replace one existing answer of a response. `None` when the reader has no response on that date."""
        # The lock lets the legacy copy below see every answer that concurrent edits committed before this one.
        # Session fetch helpers run outside a transaction, where FOR UPDATE is released at once; execute() keeps it until commit.
        note_id_query = sa.select(LessonNoteModel.id).where(LessonNoteModel.user_id == user_id).where(LessonNoteModel.date == note_date)
        if affected_rows(await self._session.execute(note_id_query.with_for_update())) < 1:
            return None
        note_id = await self._session.fetchval(note_id_query)
        await (
            self._session.update(ReflectionAnswerModel)
            .values(answer=answer, updated_at=sa.func.now())
            .where(ReflectionAnswerModel.lesson_note_id == note_id)
            .where(ReflectionAnswerModel.question_id == question_id)
            .execute()
        )
        await (
            self._session.update(LessonNoteModel)
            .values(reflect_answers=ordered_answers(), updated_at=sa.func.now())
            .where(LessonNoteModel.id == note_id)
            .execute()
        )
        return await self.get_lesson_note(user_id, note_date)

    async def update_lesson_note_body(self, user_id: UUID, note_date: date, body: str | None) -> LessonNote | None:
        """Replace only the optional note of an existing response. `None` when the reader has no response on that date."""
        updated = await (
            self._session.update(LessonNoteModel)
            .values(body=body, updated_at=sa.func.now())
            .where(LessonNoteModel.user_id == user_id)
            .where(LessonNoteModel.date == note_date)
            .execute()
        )
        if affected_rows(updated) < 1:
            return None
        return await self.get_lesson_note(user_id, note_date)

    async def get_devotion(self, devotion_id: UUID) -> DevotionEntity | None:
        devotion = await (
            self._session.select(Devotion.id, Devotion.passage_start, Devotion.passage_end, Devotion.status)
            .where(Devotion.id == devotion_id)
            .fetchrow(as_model=DevotionEntity)
        )
        if devotion is None:
            return None
        translations = await (
            self._session.select(
                DevotionTranslation.locale_id,
                _locale_code().label("locale_code"),
                ordered_prompts().label("reflect"),
                DevotionTranslation.apply,
                DevotionTranslation.pray,
            )
            .join(SystemLocale, SystemLocale.id == DevotionTranslation.locale_id)
            .where(DevotionTranslation.devotion_id == devotion_id)
            .order_by(SystemLocale.sequence)
            .fetch(as_model=DevotionTranslationEntity)
        )
        return devotion.model_copy(update={"translations": translations or [], "questions": await self._list_authored_questions(devotion_id)})

    async def _list_authored_questions(self, devotion_id: UUID) -> list[AuthoredReflectionQuestion]:
        rows = await (
            self._session.select(ReflectionQuestionModel.id, ReflectionQuestionModel.position)
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .where(_is_authored())
            .order_by(ReflectionQuestionModel.position)
            .fetch()
        )
        questions = [AuthoredReflectionQuestion(id=row["id"], position=row["position"]) for row in rows or []]
        if not questions:
            return []
        prompts = await (
            self._session.select(
                ReflectionQuestionTranslation.question_id,
                ReflectionQuestionTranslation.locale_id,
                _locale_code().label("locale_code"),
                ReflectionQuestionTranslation.prompt,
            )
            .join(SystemLocale, SystemLocale.id == ReflectionQuestionTranslation.locale_id)
            .where(ReflectionQuestionTranslation.question_id.in_([question.id for question in questions]))
            .order_by(SystemLocale.sequence)
            .fetch()
        )
        by_question = {question.id: question for question in questions}
        for row in prompts or []:
            by_question[row["question_id"]].translations.append(
                ReflectionPrompt(locale_id=row["locale_id"], locale_code=row["locale_code"], prompt=row["prompt"])
            )
        return questions

    async def lock_devotion(self, devotion_id: UUID) -> None:
        await self._session.execute(sa.select(Devotion.id).where(Devotion.id == devotion_id).with_for_update())

    async def append_reflection_question(self, devotion_id: UUID, question_id: UUID, prompts: Sequence[ReflectionPrompt]) -> None:
        last_position = await (
            self._session.select(sa.func.coalesce(sa.func.max(ReflectionQuestionModel.position), 0))
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .fetchval()
        )
        await self._session.insert(ReflectionQuestionModel).values(id=question_id, devotion_id=devotion_id, position=last_position + 1).execute()
        await self.replace_reflection_prompts(question_id, prompts)

    async def replace_reflection_prompts(self, question_id: UUID, prompts: Sequence[ReflectionPrompt]) -> None:
        await (
            self._session.delete(ReflectionQuestionTranslation)
            .where(ReflectionQuestionTranslation.question_id == question_id)
            .where(ReflectionQuestionTranslation.locale_id.not_in([prompt.locale_id for prompt in prompts]))
            .execute()
        )
        for prompt in prompts:
            await (
                self._session.insert(ReflectionQuestionTranslation)
                .values(question_id=question_id, locale_id=prompt.locale_id, prompt=prompt.prompt)
                .on_conflict_do_update(index_elements=["question_id", "locale_id"], set_={"prompt": prompt.prompt, "updated_at": sa.func.now()})
                .execute()
            )

    async def reorder_reflection_questions(self, devotion_id: UUID, question_ids: Sequence[UUID]) -> None:
        existing = await (
            self._session.select(ReflectionQuestionModel.id)
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .order_by(ReflectionQuestionModel.position)
            .fetchvals()
        )
        listed = set(question_ids)
        order = [*question_ids, *(question_id for question_id in existing or [] if question_id not in listed)]
        if not order:
            return
        # One statement, so the deferrable unique position constraint sees only the final order.
        await (
            self._session.update(ReflectionQuestionModel)
            .values(
                position=sa.case(
                    {question_id: sa.cast(sa.literal(position), sa.Integer) for position, question_id in enumerate(order, start=1)},
                    value=ReflectionQuestionModel.id,
                ),
                updated_at=sa.func.now(),
            )
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .execute()
        )

    async def question_has_answers(self, question_id: UUID) -> bool:
        answer_id = await self._session.select(ReflectionAnswerModel.id).where(ReflectionAnswerModel.question_id == question_id).limit(1).fetchval()
        return answer_id is not None

    async def delete_reflection_question(self, devotion_id: UUID, question_id: UUID) -> None:
        await (
            self._session.delete(ReflectionQuestionModel)
            .where(ReflectionQuestionModel.id == question_id)
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .execute()
        )
        # Listing no question keeps the current order and renumbers it from 1.
        await self.reorder_reflection_questions(devotion_id, [])

    async def copy_translations(self, source_devotion_id: UUID, target_devotion_id: UUID) -> None:
        """Copy Apply and Pray per locale; the legacy prompt list is taken from the source's current questions."""
        await self._session.execute(
            sa.insert(DevotionTranslation).from_select(
                ["devotion_id", "locale_id", "reflect", "apply", "pray"],
                sa.select(
                    sa.literal(target_devotion_id, type_=DevotionTranslation.devotion_id.type),
                    DevotionTranslation.locale_id,
                    ordered_prompts(),
                    DevotionTranslation.apply,
                    DevotionTranslation.pray,
                ).where(DevotionTranslation.devotion_id == source_devotion_id),
            )
        )

    async def insert_devotion(self, devotion_id: UUID, passage_start: str, passage_end: str) -> None:
        await (
            self._session.insert(Devotion)
            .values(id=devotion_id, passage_start=passage_start, passage_end=passage_end, status=DevotionStatus.DRAFT.value)
            .execute()
        )

    async def update_devotion(self, devotion_id: UUID, passage_start: str, passage_end: str) -> int:
        result = await self._session.update(Devotion).values(passage_start=passage_start, passage_end=passage_end).where(Devotion.id == devotion_id).execute()
        return affected_rows(result)

    async def update_devotion_status(self, devotion_id: UUID, status: DevotionStatus) -> int:
        result = await self._session.update(Devotion).values(status=status.value).where(Devotion.id == devotion_id).execute()
        return affected_rows(result)

    async def is_devotion_scheduled(self, devotion_id: UUID) -> bool:
        schedule_id = await self._session.select(DevotionDailyLessonSchedule.id).where(DevotionDailyLessonSchedule.devotion_id == devotion_id).fetchval()
        return schedule_id is not None

    async def is_devotion_scheduled_through(self, devotion_id: UUID, last_date: date) -> bool:
        schedule_id = await (
            self._session.select(DevotionDailyLessonSchedule.id)
            .where(DevotionDailyLessonSchedule.devotion_id == devotion_id)
            .where(DevotionDailyLessonSchedule.date <= last_date)
            .limit(1)
            .fetchval()
        )
        return schedule_id is not None

    async def has_reflection_answers(self, devotion_id: UUID) -> bool:
        answer_id = await (
            self._session.select(ReflectionAnswerModel.id)
            .join(ReflectionQuestionModel, ReflectionQuestionModel.id == ReflectionAnswerModel.question_id)
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .limit(1)
            .fetchval()
        )
        return answer_id is not None

    async def delete_devotion(self, devotion_id: UUID) -> int:
        result = await self._session.delete(Devotion).where(Devotion.id == devotion_id).execute()
        return affected_rows(result)

    async def resolve_locale(self, locale_code: str) -> Locale | None:
        return await (
            self._session.select(
                SystemLocale.id,
                SystemLocale.language_code,
                SystemLocale.script_code,
                SystemLocale.region_code,
                SystemLocale.name,
                SystemLocale.native_name,
                SystemLocale.is_active,
                SystemLocale.is_default,
            )
            .where(SystemLocale.is_deleted == False)
            .where(sa.func.lower(sa.func.concat_ws("-", SystemLocale.language_code, SystemLocale.script_code, SystemLocale.region_code)) == locale_code.lower())
            .fetchrow(as_model=Locale)
        )

    async def list_active_locales(self) -> list[Locale]:
        locales = await (
            self._session.select(
                SystemLocale.id,
                SystemLocale.language_code,
                SystemLocale.script_code,
                SystemLocale.region_code,
                SystemLocale.name,
                SystemLocale.native_name,
                SystemLocale.is_active,
                SystemLocale.is_default,
            )
            .where(SystemLocale.is_deleted == False)
            .where(SystemLocale.is_active == True)
            .order_by(SystemLocale.sequence)
            .fetch(as_model=Locale)
        )
        return locales or []

    async def list_translation_locale_ids(self, devotion_id: UUID) -> set[UUID]:
        locale_ids = await self._session.select(DevotionTranslation.locale_id).where(DevotionTranslation.devotion_id == devotion_id).fetchvals()
        return set(locale_ids)

    async def upsert_translation(self, devotion_id: UUID, locale_id: UUID, reflect: list[str] | None, apply: str, pray: str) -> None:
        """Save one locale's text. `reflect` is the legacy prompt list, also stored as normalized Reflection questions; None leaves the questions alone."""
        # Locales saved at the same time share the Devotion's questions, so take turns.
        await self.lock_devotion(devotion_id)
        updates = {"apply": sa.literal_column("excluded.apply"), "pray": sa.literal_column("excluded.pray"), "updated_at": sa.func.now()}
        if reflect is not None:
            updates["reflect"] = sa.literal_column("excluded.reflect")
        await (
            self._session.insert(DevotionTranslation)
            .values(devotion_id=devotion_id, locale_id=locale_id, reflect=reflect or [], apply=apply, pray=pray)
            .on_conflict_do_update(index_elements=["devotion_id", "locale_id"], set_=updates)
            .execute()
        )
        if reflect is not None:
            await self._save_prompts_by_order(devotion_id, locale_id, reflect)

    async def _save_prompts_by_order(self, devotion_id: UUID, locale_id: UUID, prompts: list[str]) -> None:
        """Legacy adapter: the nth prompt is this locale's text for the Devotion's nth question."""
        existing = await (
            self._session.select(ReflectionQuestionModel.id, ReflectionQuestionModel.position, _is_authored().label("is_authored"))
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .order_by(ReflectionQuestionModel.position)
            .fetch()
        )
        # A question that only keeps a reader's answer must not take new wording; a blank new question may.
        question_ids = [row["id"] for row in existing if row["is_authored"]]
        last_position = existing[-1]["position"] if existing else 0
        for position in range(last_position + 1, last_position + 1 + len(prompts) - len(question_ids)):
            question_id = uuid7()
            await self._session.insert(ReflectionQuestionModel).values(id=question_id, devotion_id=devotion_id, position=position).execute()
            question_ids.append(question_id)
        for question_id, prompt in zip(question_ids, prompts):
            await (
                self._session.insert(ReflectionQuestionTranslation)
                .values(question_id=question_id, locale_id=locale_id, prompt=prompt)
                .on_conflict_do_update(index_elements=["question_id", "locale_id"], set_={"prompt": prompt, "updated_at": sa.func.now()})
                .execute()
            )
        await self._remove_prompts(question_ids[len(prompts) :], locale_id)

    async def _remove_prompts(self, question_ids: list[UUID], locale_id: UUID) -> None:
        """Drop this locale's text, then each question left with neither a prompt nor a reader's answer."""
        if not question_ids:
            return
        await (
            self._session.delete(ReflectionQuestionTranslation)
            .where(ReflectionQuestionTranslation.question_id.in_(question_ids))
            .where(ReflectionQuestionTranslation.locale_id == locale_id)
            .execute()
        )
        await (
            self._session.delete(ReflectionQuestionModel)
            .where(ReflectionQuestionModel.id.in_(question_ids))
            .where(~_has_prompt())
            .where(~sa.exists().where(ReflectionAnswerModel.question_id == ReflectionQuestionModel.id))
            .execute()
        )

    async def _list_questions(self, devotion_id: UUID, locale_id: UUID) -> list[ReflectionQuestion]:
        questions = await (
            self._session.select(ReflectionQuestionModel.id, ReflectionQuestionModel.position, ReflectionQuestionTranslation.prompt)
            .join(ReflectionQuestionTranslation, ReflectionQuestionTranslation.question_id == ReflectionQuestionModel.id)
            .where(ReflectionQuestionModel.devotion_id == devotion_id)
            .where(ReflectionQuestionTranslation.locale_id == locale_id)
            .order_by(ReflectionQuestionModel.position)
            .fetch(as_model=ReflectionQuestion)
        )
        return questions or []

    async def fetch_devotion_pages(
        self, page: int, page_size: int, status: DevotionStatus | None, missing_locale_id: UUID | None
    ) -> tuple[list[DevotionEntity], int]:
        query = self._session.select(Devotion.id, Devotion.passage_start, Devotion.passage_end, Devotion.status).select_from(Devotion)
        if missing_locale_id is not None:
            query = query.outerjoin(
                DevotionTranslation, sa.and_(DevotionTranslation.devotion_id == Devotion.id, DevotionTranslation.locale_id == missing_locale_id)
            ).where(DevotionTranslation.id.is_(None))
        if status is not None:
            query = query.where(Devotion.status == status.value)
        items, total = (
            await query.order_by(Devotion.updated_at.desc()).limit(page_size).offset(page * page_size).fetchpages(no_order_by=False, as_model=DevotionEntity)
        )
        return items or [], total

    async def fetch_daily_lesson(
        self, lesson_date: date, locale_id: UUID | None, locale_code: str | None, include_authored_sections: bool
    ) -> ScheduledDailyLesson | None:
        if locale_id is None or locale_code is None:
            return None

        language = locale_code.split("-", maxsplit=1)[0]
        selected_columns = [Devotion.id, Devotion.passage_start, Devotion.passage_end]
        if include_authored_sections:
            selected_columns.extend([DevotionTranslation.reflect, DevotionTranslation.apply, DevotionTranslation.pray])
        scheduled_passage = await (
            self._session.select(*selected_columns)
            .join(DevotionDailyLessonSchedule, DevotionDailyLessonSchedule.devotion_id == Devotion.id)
            .join(DevotionTranslation, DevotionTranslation.devotion_id == Devotion.id)
            .where(DevotionDailyLessonSchedule.date == lesson_date)
            .where(DevotionTranslation.locale_id == locale_id)
            .where(Devotion.status == DevotionStatus.READY.value)
            .fetchrow()
        )
        if not scheduled_passage:
            return None

        start_book = scheduled_passage["passage_start"].split(".", maxsplit=1)[0]
        book_id = await (
            self._session.select(BibleBook.id)
            .join(BibleVersion, BibleBook.bible_version_id == BibleVersion.id)
            .where(BibleVersion.is_active == True)  # noqa: E712
            .where(BibleVersion.language_tag.ilike(f"{language}%"))
            .where(BibleBook.book_code == start_book)
            .order_by(BibleVersion.youversion_bible_id)
            .fetchval()
        )
        questions = await self._list_questions(scheduled_passage["id"], locale_id) if include_authored_sections else []
        return ScheduledDailyLesson(
            date=lesson_date,
            passage_start=scheduled_passage["passage_start"],
            passage_end=scheduled_passage["passage_end"],
            book_id=book_id,
            reflect=([question.prompt for question in questions] or scheduled_passage["reflect"]) if include_authored_sections else None,
            questions=questions,
            apply=scheduled_passage["apply"] if include_authored_sections else None,
            pray=scheduled_passage["pray"] if include_authored_sections else None,
        )
