"""Legacy ordered arrays derived from normalized Reflection questions and answers (ADR 0019).

Existing clients pair `reflect` prompts with `reflects` answers by index. Both arrays are ordered by the question's
current position. The JSONB columns answer only for rows without normalized data: content written before the reflection
tables existed, and responses saved on a date with no scheduled questions.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by

from portal.models import DevotionTranslation, LessonNote, ReflectionAnswer, ReflectionQuestion, ReflectionQuestionTranslation


def ordered_prompts() -> sa.ColumnElement:
    """Prompts of the enclosing query's `DevotionTranslation` row."""
    prompts = (
        sa.select(sa.func.jsonb_agg(aggregate_order_by(ReflectionQuestionTranslation.prompt, ReflectionQuestion.position), type_=JSONB))
        .join(ReflectionQuestion, ReflectionQuestion.id == ReflectionQuestionTranslation.question_id)
        .where(ReflectionQuestion.devotion_id == DevotionTranslation.devotion_id)
        .where(ReflectionQuestionTranslation.locale_id == DevotionTranslation.locale_id)
        .correlate(DevotionTranslation)
        .scalar_subquery()
    )
    return sa.func.coalesce(prompts, DevotionTranslation.reflect, type_=JSONB)


def ordered_answers() -> sa.ColumnElement:
    """Answers of the enclosing query's `LessonNote` row."""
    answers = (
        sa.select(sa.func.jsonb_agg(aggregate_order_by(ReflectionAnswer.answer, ReflectionQuestion.position), type_=JSONB))
        .join(ReflectionQuestion, ReflectionQuestion.id == ReflectionAnswer.question_id)
        .where(ReflectionAnswer.lesson_note_id == LessonNote.id)
        .correlate(LessonNote)
        .scalar_subquery()
    )
    return sa.func.coalesce(answers, LessonNote.reflect_answers, type_=JSONB)
