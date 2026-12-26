"""PostgreSQL read model for the mixed Journal timeline (ROO-242).

Reads Diary entries from `journal.diaries` and Daily devotion responses from the canonical
`devotion.lesson_notes` rows that Today writes; nothing is copied into a Journal table.
"""

from datetime import date, datetime
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import JSONB

from portal.domain.devotion.constants import DevotionStatus
from portal.domain.journal.constants import JournalSource
from portal.domain.journal.entities import TimelinePassage, TimelineRecord
from portal.infrastructure.persistence.repositories.devotion.reflection_expressions import ordered_answers, ordered_prompts
from portal.libs.database import Session
from portal.models import BibleBook, BibleVersion, Devotion, DevotionDailyLessonSchedule, DevotionTranslation, LessonNote
from portal.models.journal import Diary

_TEXT = sa.Text()


class _TimelineRow(BaseModel):
    source: JournalSource
    id: UUID
    date: date
    title: str | None
    body: str | None
    reflects: list[str] | None
    reflect_prompts: list[str] | None
    passage_start: str | None
    passage_end: str | None
    passage_ref: str | None
    created_at: datetime
    updated_at: datetime


def _part(passage_id, index: int):
    return sa.func.split_part(passage_id, sa.literal(".", _TEXT), sa.literal(index, sa.Integer()), type_=_TEXT)


def _passage_ref(book_title, passage_start, passage_end):
    """Same `Book C:V–C:V` shape as Today's `passage.ref`, built from the lesson's passage address."""
    start = book_title + " " + _part(passage_start, 2) + ":" + _part(passage_start, 3)
    end = "–" + _part(passage_end, 2) + ":" + _part(passage_end, 3)
    return sa.case((_part(passage_start, 1) != _part(passage_end, 1), sa.null()), (passage_start == passage_end, start), else_=start + end)


def _timeline_order(timeline: sa.Subquery) -> list[sa.ColumnElement]:
    return [timeline.c.date.desc(), timeline.c.created_at.desc(), timeline.c.id.desc()]


class _DateRow(BaseModel):
    date: date


class JournalTimelineRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    @staticmethod
    def _diary_select(*, user_id: UUID, record_date: date | None, text: str | None):
        query = sa.select(
            sa.literal(JournalSource.DIARY.value, _TEXT).label("source"),
            Diary.id.label("id"),
            Diary.date.label("date"),
            sa.cast(Diary.title, _TEXT).label("title"),
            Diary.body.label("body"),
            sa.cast(sa.null(), JSONB).label("reflects"),
            sa.cast(sa.null(), JSONB).label("reflect_prompts"),
            sa.cast(sa.null(), _TEXT).label("passage_start"),
            sa.cast(sa.null(), _TEXT).label("passage_end"),
            sa.cast(sa.null(), _TEXT).label("passage_ref"),
            Diary.created_at.label("created_at"),
            Diary.updated_at.label("updated_at"),
        ).where(Diary.user_id == user_id)
        if record_date is not None:
            query = query.where(Diary.date == record_date)
        if text:
            query = query.where(sa.or_(Diary.title.icontains(text, autoescape=True), Diary.body.icontains(text, autoescape=True)))
        return query

    @staticmethod
    def _devotion_response_select(*, user_id: UUID, record_date: date | None, text: str | None, locale_id: UUID | None, locale_code: str | None):
        lesson = (
            sa.select(
                DevotionDailyLessonSchedule.date.label("date"),
                Devotion.id.label("devotion_id"),
                sa.cast(Devotion.passage_start, _TEXT).label("passage_start"),
                sa.cast(Devotion.passage_end, _TEXT).label("passage_end"),
            )
            .join(Devotion, Devotion.id == DevotionDailyLessonSchedule.devotion_id)
            .where(Devotion.status == DevotionStatus.READY.value)
            .subquery("lesson")
        )
        if locale_code:
            language = locale_code.split("-", maxsplit=1)[0]
            book_title = (
                sa.select(sa.cast(BibleBook.title, _TEXT))
                .join(BibleVersion, BibleBook.bible_version_id == BibleVersion.id)
                .where(BibleVersion.is_active == sa.true())
                .where(BibleVersion.language_tag.ilike(f"{language}%"))
                .where(BibleBook.book_code == _part(lesson.c.passage_start, 1))
                .order_by(BibleVersion.youversion_bible_id)
                .limit(1)
                .scalar_subquery()
            )
            passage_ref = _passage_ref(book_title, lesson.c.passage_start, lesson.c.passage_end)
        else:
            passage_ref = sa.cast(sa.null(), _TEXT)

        query = (
            sa.select(
                sa.literal(JournalSource.DEVOTION.value, _TEXT).label("source"),
                LessonNote.id.label("id"),
                LessonNote.date.label("date"),
                sa.cast(sa.null(), _TEXT).label("title"),
                LessonNote.body.label("body"),
                ordered_answers().label("reflects"),
                ordered_prompts().label("reflect_prompts"),
                lesson.c.passage_start.label("passage_start"),
                lesson.c.passage_end.label("passage_end"),
                passage_ref.label("passage_ref"),
                LessonNote.created_at.label("created_at"),
                LessonNote.updated_at.label("updated_at"),
            )
            .select_from(LessonNote)
            .outerjoin(lesson, lesson.c.date == LessonNote.date)
            .outerjoin(DevotionTranslation, sa.and_(DevotionTranslation.devotion_id == lesson.c.devotion_id, DevotionTranslation.locale_id == locale_id))
            .where(LessonNote.user_id == user_id)
        )
        if record_date is not None:
            query = query.where(LessonNote.date == record_date)
        if text:
            answer = sa.func.jsonb_array_elements_text(ordered_answers()).table_valued("value").alias("answer")
            matching_answer = sa.exists(sa.select(sa.literal_column("1")).select_from(answer).where(answer.c.value.icontains(text, autoescape=True)))
            query = query.where(sa.or_(LessonNote.body.icontains(text, autoescape=True), matching_answer, passage_ref.icontains(text, autoescape=True)))
        return query

    def _timeline(
        self, *, user_id: UUID, source: JournalSource | None, record_date: date | None, text: str | None, locale_id: UUID | None, locale_code: str | None
    ):
        branches = []
        if source in (None, JournalSource.DIARY):
            branches.append(self._diary_select(user_id=user_id, record_date=record_date, text=text))
        if source in (None, JournalSource.DEVOTION):
            branches.append(self._devotion_response_select(user_id=user_id, record_date=record_date, text=text, locale_id=locale_id, locale_code=locale_code))
        return sa.union_all(*branches).subquery("timeline") if len(branches) > 1 else branches[0].subquery("timeline")

    @staticmethod
    def _to_record(row: _TimelineRow) -> TimelineRecord:
        passage = (
            TimelinePassage(start=row.passage_start, end=row.passage_end, ref=row.passage_ref)
            if row.passage_start is not None and row.passage_end is not None
            else None
        )
        return TimelineRecord(
            source=row.source,
            id=row.id,
            date=row.date,
            title=row.title,
            body=row.body,
            reflects=row.reflects,
            reflect_prompts=row.reflect_prompts,
            passage=passage,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list_for_user(
        self,
        *,
        user_id: UUID,
        source: JournalSource | None,
        record_date: date | None,
        text: str | None,
        locale_id: UUID | None,
        locale_code: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[TimelineRecord], int]:
        timeline = self._timeline(user_id=user_id, source=source, record_date=record_date, text=text, locale_id=locale_id, locale_code=locale_code)
        rows, total = await (
            self._session.select(*timeline.c)
            .select_from(timeline)
            .order_by(_timeline_order(timeline))
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(as_model=_TimelineRow)
        )
        return [self._to_record(row) for row in rows or []], int(total or 0)

    async def list_for_user_in_range(
        self, *, user_id: UUID, from_date: date, to_date: date, locale_id: UUID | None, locale_code: str | None
    ) -> list[TimelineRecord]:
        timeline = self._timeline(user_id=user_id, source=None, record_date=None, text=None, locale_id=locale_id, locale_code=locale_code)
        rows = await (
            self._session.select(*timeline.c)
            .select_from(timeline)
            .where(timeline.c.date.between(from_date, to_date))
            .order_by(_timeline_order(timeline))
            .fetch(as_model=_TimelineRow)
        )
        return [self._to_record(row) for row in rows or []]

    async def get_for_user(
        self, *, user_id: UUID, source: JournalSource, record_id: UUID, locale_id: UUID | None, locale_code: str | None
    ) -> TimelineRecord | None:
        timeline = self._timeline(user_id=user_id, source=source, record_date=None, text=None, locale_id=locale_id, locale_code=locale_code)
        row = await self._session.select(*timeline.c).select_from(timeline).where(timeline.c.id == record_id).fetchrow(as_model=_TimelineRow)
        return self._to_record(row) if row else None

    async def list_record_dates(self, *, user_id: UUID, from_date: date, to_date: date, source: JournalSource | None) -> list[date]:
        branches = []
        if source in (None, JournalSource.DIARY):
            branches.append(sa.select(Diary.date.label("date")).where(Diary.user_id == user_id).where(Diary.date.between(from_date, to_date)))
        if source in (None, JournalSource.DEVOTION):
            branches.append(sa.select(LessonNote.date.label("date")).where(LessonNote.user_id == user_id).where(LessonNote.date.between(from_date, to_date)))
        dates = sa.union(*branches).subquery("record_dates") if len(branches) > 1 else branches[0].distinct().subquery("record_dates")
        rows = await self._session.select(dates.c.date).select_from(dates).order_by(dates.c.date).fetch(as_model=_DateRow)
        return [row.date for row in rows or []]
