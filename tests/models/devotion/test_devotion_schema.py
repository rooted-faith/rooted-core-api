import sqlalchemy as sa

from portal.models import (
    Devotion,
    DevotionDailyLessonSchedule,
    DevotionTranslation,
    LessonNote,
    ReflectionAnswer,
    ReflectionQuestion,
    ReflectionQuestionTranslation,
)


def test_devotion_maps_passage_and_two_state_status_to_devotion_schema():
    assert Devotion.__table__.schema == "devotion"
    assert Devotion.__tablename__ == "devotions"
    assert {"passage_start", "passage_end", "status"} <= set(Devotion.__table__.c.keys())
    status_constraint = next(item for item in Devotion.__table__.constraints if isinstance(item, sa.CheckConstraint))
    assert "draft" in str(status_constraint.sqltext)
    assert "ready" in str(status_constraint.sqltext)


def test_devotion_translation_is_unique_per_devotion_and_locale():
    assert DevotionTranslation.__table__.schema == "devotion"
    assert DevotionTranslation.__tablename__ == "translations"
    unique_columns = [
        {column.name for column in constraint.columns}
        for constraint in DevotionTranslation.__table__.constraints
        if isinstance(constraint, sa.UniqueConstraint)
    ]
    assert {"devotion_id", "locale_id"} in unique_columns
    assert isinstance(DevotionTranslation.__table__.c.reflect.type, sa.JSON)
    assert {"apply", "pray"} <= set(DevotionTranslation.__table__.c.keys())


def test_daily_lesson_schedule_is_unique_by_date_and_reuses_devotions():
    assert DevotionDailyLessonSchedule.__table__.schema == "devotion"
    assert DevotionDailyLessonSchedule.__tablename__ == "daily_lesson_schedule"
    assert DevotionDailyLessonSchedule.__table__.c.date.unique is True
    assert DevotionDailyLessonSchedule.__table__.c.devotion_id.unique is not True


def test_lesson_note_is_unique_per_user_and_date_with_optional_body_and_reflect_answers():
    table = LessonNote.__table__
    assert table.schema == "devotion"
    assert table.name == "lesson_notes"
    assert table.c.body.nullable is True
    assert isinstance(table.c.reflect_answers.type, sa.JSON)
    assert table.c.reflect_answers.nullable is False
    unique_columns = [{column.name for column in constraint.columns} for constraint in table.constraints if isinstance(constraint, sa.UniqueConstraint)]
    assert {"user_id", "date"} in unique_columns
    user_fks = [fk for fk in table.foreign_keys if fk.parent.name == "user_id"]
    assert len(user_fks) == 1
    assert user_fks[0].ondelete == "CASCADE"


def _unique_columns(model) -> list[set[str]]:
    return [{column.name for column in item.columns} for item in model.__table__.constraints if isinstance(item, sa.UniqueConstraint)]


def test_reflection_tables_keep_one_position_prompt_and_answer_per_owner():
    assert (ReflectionQuestion.__table__.fullname, ReflectionAnswer.__table__.fullname) == ("devotion.reflection_questions", "devotion.reflection_answers")
    assert _unique_columns(ReflectionQuestion) == [{"devotion_id", "position"}]
    assert _unique_columns(ReflectionQuestionTranslation) == [{"question_id", "locale_id"}]
    assert _unique_columns(ReflectionAnswer) == [{"lesson_note_id", "question_id"}]


def test_answers_go_with_their_response_but_block_removal_of_their_question():
    on_delete = {key.parent.name: key.ondelete for key in ReflectionAnswer.__table__.foreign_keys}
    assert on_delete == {"lesson_note_id": "CASCADE", "question_id": None}
