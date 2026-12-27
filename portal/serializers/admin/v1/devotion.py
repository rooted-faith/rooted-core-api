"""Admin Devotion authoring and scheduling serializers."""

from datetime import date
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from portal.domain.devotion.constants import DevotionStatus
from portal.serializers.mixins import PaginationBaseResponseModel
from portal.serializers.mixins.model_mixins import UUIDBaseModel


class AdminDevotionCreate(BaseModel):
    passage_start: str = Field(min_length=1, max_length=50, serialization_alias="passageStart")
    passage_end: str = Field(min_length=1, max_length=50, serialization_alias="passageEnd")


class AdminDevotionUpdate(AdminDevotionCreate):
    pass


class AdminDevotionTranslationUpsert(BaseModel):
    reflect: list[str] | None = Field(default=None, description="Legacy ordered prompts. Omit to leave the Reflection questions unchanged.")
    apply: str = Field(min_length=1)
    pray: str = Field(min_length=1)


class AdminReflectionPromptInput(BaseModel):
    locale_code: str = Field(min_length=1, max_length=64, serialization_alias="localeCode")
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AdminReflectionQuestionSave(BaseModel):
    translations: list[AdminReflectionPromptInput] = Field(default_factory=list, description="The question's full wording; locales left out lose their prompt.")


class AdminReflectionQuestionWordingItem(AdminReflectionQuestionSave):
    question_id: UUID = Field(serialization_alias="questionId")


class AdminReflectionQuestionsReword(BaseModel):
    questions: list[AdminReflectionQuestionWordingItem] = Field(
        min_length=1, description="Each question listed gets exactly this wording; questions left out keep theirs."
    )


class AdminReflectionQuestionOrder(BaseModel):
    question_ids: list[UUID] = Field(min_length=1, serialization_alias="questionIds")


class AdminDevotionQuery(BaseModel):
    page: int = Field(default=0, ge=0)
    page_size: int = Field(default=10, ge=1, le=100, serialization_alias="pageSize")
    status: DevotionStatus | None = None
    missing_locale: str | None = Field(default=None, serialization_alias="missingLocale")


class AdminDevotionTranslation(BaseModel):
    locale_id: UUID = Field(serialization_alias="localeId")
    locale_code: str = Field(serialization_alias="localeCode")
    reflect: list[str] = Field(default_factory=list)
    apply: str
    pray: str


class AdminDevotionItem(UUIDBaseModel):
    passage_start: str = Field(serialization_alias="passageStart")
    passage_end: str = Field(serialization_alias="passageEnd")
    status: DevotionStatus


class AdminReflectionPrompt(BaseModel):
    locale_id: UUID = Field(serialization_alias="localeId")
    locale_code: str = Field(serialization_alias="localeCode")
    prompt: str


class AdminReflectionQuestion(BaseModel):
    id: UUID
    position: int
    translations: list[AdminReflectionPrompt] = Field(default_factory=list)


class AdminDevotionDetail(AdminDevotionItem):
    translations: list[AdminDevotionTranslation] = Field(default_factory=list)
    questions: list[AdminReflectionQuestion] = Field(default_factory=list)


class AdminDevotionPages(PaginationBaseResponseModel):
    total_pages: int = Field(serialization_alias="totalPages")
    items: list[AdminDevotionItem] = Field(default_factory=list)


class AdminDailyLessonScheduleUpsert(BaseModel):
    devotion_id: UUID = Field(serialization_alias="devotionId")


class AdminDailyLessonScheduleQuery(BaseModel):
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")


class AdminDailyLessonScheduleItem(BaseModel):
    date: date
    devotion_id: UUID | None = Field(default=None, serialization_alias="devotionId")


class AdminDailyLessonScheduleRange(BaseModel):
    items: list[AdminDailyLessonScheduleItem] = Field(default_factory=list)
    scheduled_through: date | None = Field(default=None, serialization_alias="scheduledThrough")
