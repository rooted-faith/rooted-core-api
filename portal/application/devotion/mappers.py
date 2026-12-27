from datetime import date

from portal.application.devotion.commands import (
    CompleteDailyDevotionCommand,
    CreateDevotionCommand,
    DailyLessonScheduleQuery,
    DevotionPagesQuery,
    ReflectionAnswerCommand,
    ReflectionPromptCommand,
    ReflectionQuestionWordingItem,
    ReorderReflectionQuestionsCommand,
    RewordReflectionQuestionsCommand,
    SaveReflectionQuestionCommand,
    ScheduleDailyLessonCommand,
    UpdateDevotionCommand,
    UpsertDevotionTranslationCommand,
    UpsertLessonNoteCommand,
)
from portal.application.devotion.results import (
    CompletionEligibilityResult,
    DailyDevotionCompletionResult,
    DailyLessonScheduleRangeResult,
    DailyLessonScheduleResult,
    DevotionDetailResult,
    DevotionListItemResult,
    DevotionPageResult,
    DevotionTranslationResult,
    EncounterResult,
    RhythmResult,
)
from portal.domain.devotion.entities import AnonymousDailyLesson, DailyLesson, LessonNote, StartEvidence
from portal.serializers.admin.v1.devotion import (
    AdminDailyLessonScheduleItem,
    AdminDailyLessonScheduleQuery,
    AdminDailyLessonScheduleRange,
    AdminDailyLessonScheduleUpsert,
    AdminDevotionCreate,
    AdminDevotionDetail,
    AdminDevotionItem,
    AdminDevotionPages,
    AdminDevotionQuery,
    AdminDevotionTranslation,
    AdminDevotionTranslationUpsert,
    AdminDevotionUpdate,
    AdminReflectionQuestion,
    AdminReflectionQuestionOrder,
    AdminReflectionQuestionSave,
    AdminReflectionQuestionsReword,
)
from portal.serializers.apis.v1.devotion import (
    AnonymousDailyLessonResponse,
    CompletionEligibilityResponse,
    DailyDevotionCompletionRequest,
    DailyDevotionCompletionResponse,
    DailyLessonResponse,
    EncounterResponse,
    LessonNoteResponse,
    LessonNoteUpsertRequest,
    LessonStartResponse,
    PassageResponse,
    ReflectionQuestionResponse,
    RhythmResponse,
)


def anonymous_daily_lesson_to_api(result: AnonymousDailyLesson) -> AnonymousDailyLessonResponse:
    return AnonymousDailyLessonResponse(date=result.date, passage=PassageResponse(**result.passage.model_dump()), locked=result.locked)


def daily_lesson_to_api(result: AnonymousDailyLesson | DailyLesson) -> AnonymousDailyLessonResponse | DailyLessonResponse:
    if isinstance(result, DailyLesson):
        return DailyLessonResponse(
            date=result.date,
            passage=PassageResponse(**result.passage.model_dump()),
            reflect=result.reflect,
            questions=[ReflectionQuestionResponse(**question.model_dump()) for question in result.questions],
            apply=result.apply,
            pray=result.pray,
            note=lesson_note_to_api(result.note) if result.note else None,
            locked=result.locked,
        )
    return anonymous_daily_lesson_to_api(result)


def encounter_result_to_api(result: EncounterResult) -> EncounterResponse:
    return EncounterResponse.model_validate(result, from_attributes=True)


def start_evidence_to_api(result: StartEvidence) -> LessonStartResponse:
    return LessonStartResponse.model_validate(result, from_attributes=True)


def completion_eligibility_to_api(result: CompletionEligibilityResult) -> CompletionEligibilityResponse:
    return CompletionEligibilityResponse.model_validate(result, from_attributes=True)


def lesson_note_to_api(result: LessonNote) -> LessonNoteResponse:
    return LessonNoteResponse.model_validate(result, from_attributes=True)


def upsert_lesson_note_to_command(model: LessonNoteUpsertRequest) -> UpsertLessonNoteCommand:
    return UpsertLessonNoteCommand(date=model.date, body=model.body, reflects=model.reflects)


def complete_daily_devotion_to_command(lesson_date: date, model: DailyDevotionCompletionRequest) -> CompleteDailyDevotionCommand:
    return CompleteDailyDevotionCommand(
        date=lesson_date, body=model.body, answers=[ReflectionAnswerCommand(question_id=answer.question_id, answer=answer.answer) for answer in model.answers]
    )


def daily_devotion_completion_to_api(result: DailyDevotionCompletionResult) -> DailyDevotionCompletionResponse:
    return DailyDevotionCompletionResponse(
        note=lesson_note_to_api(result.note), encounter=encounter_result_to_api(result.encounter), already_completed=result.already_completed
    )


def rhythm_result_to_api(result: RhythmResult) -> RhythmResponse:
    return RhythmResponse.model_validate(result, from_attributes=True)


def create_devotion_to_command(model: AdminDevotionCreate) -> CreateDevotionCommand:
    return CreateDevotionCommand(passage_start=model.passage_start, passage_end=model.passage_end)


def update_devotion_to_command(model: AdminDevotionUpdate) -> UpdateDevotionCommand:
    return UpdateDevotionCommand(passage_start=model.passage_start, passage_end=model.passage_end)


def upsert_devotion_translation_to_command(model: AdminDevotionTranslationUpsert) -> UpsertDevotionTranslationCommand:
    return UpsertDevotionTranslationCommand(reflect=model.reflect, apply=model.apply, pray=model.pray)


def save_reflection_question_to_command(model: AdminReflectionQuestionSave) -> SaveReflectionQuestionCommand:
    return SaveReflectionQuestionCommand(
        translations=[ReflectionPromptCommand(locale_code=item.locale_code, prompt=item.prompt) for item in model.translations]
    )


def reword_reflection_questions_to_command(model: AdminReflectionQuestionsReword) -> RewordReflectionQuestionsCommand:
    return RewordReflectionQuestionsCommand(
        questions=[
            ReflectionQuestionWordingItem(question_id=item.question_id, translations=save_reflection_question_to_command(item).translations)
            for item in model.questions
        ]
    )


def reorder_reflection_questions_to_command(model: AdminReflectionQuestionOrder) -> ReorderReflectionQuestionsCommand:
    return ReorderReflectionQuestionsCommand(question_ids=model.question_ids)


def devotion_pages_query_to_command(model: AdminDevotionQuery) -> DevotionPagesQuery:
    return DevotionPagesQuery(page=model.page, page_size=model.page_size, status=model.status, missing_locale=model.missing_locale)


def devotion_translation_to_api(result: DevotionTranslationResult) -> AdminDevotionTranslation:
    return AdminDevotionTranslation.model_validate(result, from_attributes=True)


def devotion_item_to_api(result: DevotionListItemResult) -> AdminDevotionItem:
    return AdminDevotionItem.model_validate(result, from_attributes=True)


def devotion_detail_to_api(result: DevotionDetailResult) -> AdminDevotionDetail:
    return AdminDevotionDetail(
        id=result.id,
        passage_start=result.passage_start,
        passage_end=result.passage_end,
        status=result.status,
        translations=[devotion_translation_to_api(item) for item in result.translations],
        questions=[AdminReflectionQuestion.model_validate(item, from_attributes=True) for item in result.questions],
    )


def devotion_page_to_api(result: DevotionPageResult) -> AdminDevotionPages:
    return AdminDevotionPages(
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        total_pages=result.total_pages,
        items=[devotion_item_to_api(item) for item in result.items],
    )


def daily_lesson_schedule_upsert_to_command(model: AdminDailyLessonScheduleUpsert) -> ScheduleDailyLessonCommand:
    return ScheduleDailyLessonCommand(devotion_id=model.devotion_id)


def daily_lesson_schedule_query_to_command(model: AdminDailyLessonScheduleQuery) -> DailyLessonScheduleQuery:
    return DailyLessonScheduleQuery(from_date=model.from_date, to_date=model.to_date)


def daily_lesson_schedule_to_api(result: DailyLessonScheduleResult) -> AdminDailyLessonScheduleItem:
    return AdminDailyLessonScheduleItem.model_validate(result, from_attributes=True)


def daily_lesson_schedule_range_to_api(result: DailyLessonScheduleRangeResult) -> AdminDailyLessonScheduleRange:
    return AdminDailyLessonScheduleRange(items=[daily_lesson_schedule_to_api(item) for item in result.items], scheduled_through=result.scheduled_through)
