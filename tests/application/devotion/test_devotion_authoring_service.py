from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest

from portal.application.devotion.commands import (
    CreateDevotionCommand,
    DailyLessonScheduleQuery,
    DevotionPagesQuery,
    ReflectionPromptCommand,
    ReflectionQuestionWordingItem,
    ReorderReflectionQuestionsCommand,
    RewordReflectionQuestionsCommand,
    SaveReflectionQuestionCommand,
    UpdateDevotionCommand,
    UpsertDevotionTranslationCommand,
)
from portal.application.devotion.devotion_service import DevotionService
from portal.application.devotion.mappers import daily_lesson_schedule_range_to_api, devotion_detail_to_api, devotion_page_to_api, devotion_translation_to_api
from portal.domain.devotion.constants import DevotionErrorCode, DevotionStatus
from portal.domain.devotion.entities import AuthoredReflectionQuestion, DailyLessonSchedule, Devotion, DevotionTranslation, ReflectionPrompt
from portal.domain.locale.entities import Locale
from portal.exceptions.responses import ConflictErrorException, NotFoundException


class StubAuthoringDevotionRepository:
    """Every question is worded in every active locale; only the translations named are present."""

    def __init__(self, *, active_locales: list[Locale], translation_locale_ids: set[UUID]):
        self.active_locales = active_locales
        self.translation_locale_ids = translation_locale_ids
        self.devotion_id = uuid4()
        self.status = DevotionStatus.DRAFT

    async def lock_devotion(self, devotion_id: UUID):
        pass

    async def get_devotion(self, devotion_id: UUID):
        translations = [
            DevotionTranslation(locale_id=locale.id, locale_code=locale.code, apply="Apply", pray="Pray")
            for locale in self.active_locales
            if locale.id in self.translation_locale_ids
        ]
        prompts = [ReflectionPrompt(locale_id=locale.id, locale_code=locale.code, prompt="Who is God?") for locale in self.active_locales]
        question = AuthoredReflectionQuestion(id=UUID(int=1), position=1, translations=prompts)
        return Devotion(id=devotion_id, passage_start="JHN.3.16", passage_end="JHN.3.16", status=self.status, translations=translations, questions=[question])

    async def list_active_locales(self):
        return self.active_locales

    async def update_devotion_status(self, devotion_id: UUID, status: str):
        self.status = status


class StubDeletableDevotionRepository:
    def __init__(self, *, scheduled: bool = False, answered: bool = False):
        self.devotion_id = uuid4()
        self.deleted = False
        self.scheduled = scheduled
        self.answered = answered

    async def get_devotion(self, devotion_id: UUID):
        if self.deleted:
            return None
        return Devotion(id=devotion_id, passage_start="JHN.3.16", passage_end="JHN.3.16", status=DevotionStatus.DRAFT)

    async def is_devotion_scheduled(self, devotion_id: UUID):
        return self.scheduled

    async def has_reflection_answers(self, devotion_id: UUID):
        return self.answered

    async def delete_devotion(self, devotion_id: UUID):
        self.deleted = True
        return 1


class InMemoryDevotionRepository:
    """Stores domain entities, like the PostgreSQL repository returns."""

    def __init__(self, active_locale: Locale):
        self.active_locale = active_locale
        self.devotions: dict[UUID, Devotion] = {}
        self.schedules: list[DailyLessonSchedule] = []

    async def insert_devotion(self, devotion_id: UUID, passage_start: str, passage_end: str):
        self.devotions[devotion_id] = Devotion(id=devotion_id, passage_start=passage_start, passage_end=passage_end, status=DevotionStatus.DRAFT)

    async def append_reflection_question(self, devotion_id: UUID, question_id: UUID, prompts: list[ReflectionPrompt]):
        devotion = self.devotions[devotion_id]
        question = AuthoredReflectionQuestion(id=question_id, position=len(devotion.questions) + 1, translations=list(prompts))
        self.devotions[devotion_id] = devotion.model_copy(update={"questions": [*devotion.questions, question]})

    async def update_devotion(self, devotion_id: UUID, passage_start: str, passage_end: str):
        self.devotions[devotion_id] = self.devotions[devotion_id].model_copy(update={"passage_start": passage_start, "passage_end": passage_end})
        return 1

    async def get_devotion(self, devotion_id: UUID):
        return self.devotions.get(devotion_id)

    async def lock_devotion(self, devotion_id: UUID):
        pass

    async def is_devotion_scheduled_through(self, devotion_id: UUID, last_date: date):
        return any(schedule.devotion_id == devotion_id and schedule.date <= last_date for schedule in self.schedules)

    async def resolve_locale(self, locale_code: str):
        return self.active_locale if locale_code == self.active_locale.code else None

    async def upsert_translation(self, devotion_id: UUID, locale_id: UUID, reflect: list[str] | None, apply: str, pray: str):
        translation = DevotionTranslation(locale_id=locale_id, locale_code=self.active_locale.code, reflect=reflect or [], apply=apply, pray=pray)
        self.devotions[devotion_id] = self.devotions[devotion_id].model_copy(update={"translations": [translation]})

    async def fetch_devotion_pages(self, page: int, page_size: int, status: DevotionStatus | None, missing_locale_id: UUID | None):
        return list(self.devotions.values()), len(self.devotions)

    async def list_daily_lesson_schedules(self, from_date: date, to_date: date):
        return self.schedules


def locale(identifier: str, language_code: str) -> Locale:
    return Locale(id=UUID(identifier), language_code=language_code, is_active=True)


@pytest.mark.asyncio
async def test_publish_devotion_rejects_when_an_active_locale_has_no_translation():
    english = locale("11111111-1111-1111-1111-111111111111", "en")
    japanese = locale("22222222-2222-2222-2222-222222222222", "ja")
    repository = StubAuthoringDevotionRepository(active_locales=[english, japanese], translation_locale_ids={english.id})
    service = DevotionService(repository, None)

    with pytest.raises(ConflictErrorException) as error:
        await service.publish_devotion(repository.devotion_id)

    assert error.value.error_code == DevotionErrorCode.TRANSLATIONS_INCOMPLETE
    assert error.value.detail == {
        "message": "Devotion cannot be marked ready until it has one to three questions and every active locale is complete",
        "errorCode": "TRANSLATIONS_INCOMPLETE",
        "questionCount": 1,
        "missingLocales": ["ja"],
        "missingPrompts": [],
    }


@pytest.mark.asyncio
async def test_publish_devotion_marks_a_complete_devotion_ready():
    english = locale("11111111-1111-1111-1111-111111111111", "en")
    japanese = locale("22222222-2222-2222-2222-222222222222", "ja")
    repository = StubAuthoringDevotionRepository(active_locales=[english, japanese], translation_locale_ids={english.id, japanese.id})
    service = DevotionService(repository, None)

    result = await service.publish_devotion(repository.devotion_id)

    assert result.status == "ready"


@pytest.mark.asyncio
async def test_publish_devotion_rechecks_the_live_catalog_after_a_locale_is_activated():
    english = locale("11111111-1111-1111-1111-111111111111", "en")
    japanese = locale("22222222-2222-2222-2222-222222222222", "ja")
    repository = StubAuthoringDevotionRepository(active_locales=[english], translation_locale_ids={english.id})
    service = DevotionService(repository, None)

    repository.active_locales.append(japanese)

    with pytest.raises(ConflictErrorException) as error:
        await service.publish_devotion(repository.devotion_id)

    assert error.value.detail["missingLocales"] == ["ja"]


@pytest.mark.asyncio
async def test_delete_devotion_removes_an_unscheduled_draft_from_the_authoring_pool():
    repository = StubDeletableDevotionRepository()
    service = DevotionService(repository, None)

    await service.delete_devotion(repository.devotion_id)

    with pytest.raises(NotFoundException):
        await service.get_devotion(repository.devotion_id)


@pytest.mark.asyncio
async def test_delete_devotion_rejects_a_scheduled_devotion():
    repository = StubDeletableDevotionRepository(scheduled=True)
    service = DevotionService(repository, None)

    with pytest.raises(ConflictErrorException) as error:
        await service.delete_devotion(repository.devotion_id)

    assert error.value.error_code == DevotionErrorCode.DEVOTION_SCHEDULED


@pytest.mark.asyncio
async def test_delete_devotion_rejects_a_devotion_with_saved_answers():
    repository = StubDeletableDevotionRepository(answered=True)

    with pytest.raises(ConflictErrorException) as error:
        await DevotionService(repository, None).delete_devotion(repository.devotion_id)

    assert error.value.error_code == DevotionErrorCode.DEVOTION_HAS_RESPONSES
    assert repository.deleted is False


@pytest.mark.asyncio
async def test_authoring_reads_and_writes_reach_the_admin_api_shape():
    english = locale("11111111-1111-1111-1111-111111111111", "en")
    repository = InMemoryDevotionRepository(english)
    service = DevotionService(repository, None)

    created = devotion_detail_to_api(await service.create_devotion(CreateDevotionCommand(passage_start="JHN.3.16", passage_end="JHN.3.16")))
    updated = devotion_detail_to_api(await service.update_devotion(created.id, UpdateDevotionCommand(passage_start="JHN.3.16", passage_end="JHN.3.18")))
    translation = devotion_translation_to_api(
        await service.upsert_devotion_translation(created.id, "en", UpsertDevotionTranslationCommand(reflect=["One?", "Two?"], apply="Apply", pray="Pray"))
    )
    detail = devotion_detail_to_api(await service.get_devotion(created.id)).model_dump(mode="json", by_alias=True)
    page = devotion_page_to_api(await service.get_devotion_pages(DevotionPagesQuery()))

    assert (updated.passage_end, updated.status) == ("JHN.3.18", "draft")
    assert translation.reflect == ["One?", "Two?"]
    assert detail["translations"] == [{"localeId": str(english.id), "localeCode": "en", "reflect": ["One?", "Two?"], "apply": "Apply", "pray": "Pray"}]
    assert [item.id for item in page.items] == [created.id]


@pytest.mark.asyncio
async def test_schedule_range_reaches_the_admin_api_shape():
    repository = InMemoryDevotionRepository(locale("11111111-1111-1111-1111-111111111111", "en"))
    devotion_id = uuid4()
    repository.schedules = [DailyLessonSchedule(date=date(2026, 9, 8), devotion_id=devotion_id)]

    result = await DevotionService(repository, None).get_daily_lesson_schedule(DailyLessonScheduleQuery(from_date=date(2026, 9, 8), to_date=date(2026, 9, 9)))

    assert daily_lesson_schedule_range_to_api(result).model_dump(mode="json", by_alias=True) == {
        "items": [{"date": "2026-09-08", "devotionId": str(devotion_id)}, {"date": "2026-09-09", "devotionId": None}],
        "scheduledThrough": "2026-09-08",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("used_on", [date(2026, 9, 7), date(2026, 9, 8), date(2026, 9, 14)], ids=str)
async def test_a_devotion_used_on_a_protected_date_keeps_its_scripture_and_questions(used_on: date):
    english = locale("11111111-1111-1111-1111-111111111111", "en")
    repository = InMemoryDevotionRepository(english)
    service = DevotionService(repository, None, now_provider=lambda: datetime(2026, 9, 8, 12, tzinfo=timezone.utc))
    created = await service.create_devotion(CreateDevotionCommand(passage_start="JHN.3.16", passage_end="JHN.3.16"))
    first, second = (question.id for question in created.questions)
    repository.schedules = [DailyLessonSchedule(date=used_on, devotion_id=created.id), DailyLessonSchedule(date=date(2027, 1, 1), devotion_id=created.id)]
    wording = SaveReflectionQuestionCommand(translations=[ReflectionPromptCommand(locale_code="en", prompt="New?")])

    for change in (
        lambda: service.update_devotion(created.id, UpdateDevotionCommand(passage_start="JHN.3.16", passage_end="JHN.3.18")),
        lambda: service.upsert_devotion_translation(created.id, "en", UpsertDevotionTranslationCommand(reflect=["New?"], apply="Apply", pray="Pray")),
        lambda: service.add_reflection_question(created.id, wording),
        lambda: service.update_reflection_question(created.id, first, wording),
        lambda: service.reword_reflection_questions(
            created.id, RewordReflectionQuestionsCommand(questions=[ReflectionQuestionWordingItem(question_id=second, translations=wording.translations)])
        ),
        lambda: service.reorder_reflection_questions(created.id, ReorderReflectionQuestionsCommand(question_ids=[second, first])),
        lambda: service.delete_reflection_question(created.id, second),
    ):
        with pytest.raises(ConflictErrorException) as error:
            await change()
        assert error.value.error_code == DevotionErrorCode.DEVOTION_PROTECTED
    assert await service.get_devotion(created.id) == created

    saved = await service.upsert_devotion_translation(created.id, "en", UpsertDevotionTranslationCommand(apply="Apply", pray="Pray"))
    assert (saved.apply, saved.pray) == ("Apply", "Pray")
