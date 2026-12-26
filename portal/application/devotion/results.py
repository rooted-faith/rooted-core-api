from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.devotion.constants import DevotionStatus
from portal.domain.devotion.entities import LessonNote


class EncounterResult(BaseModel):
    date: date
    current_streak: int
    longest_streak: int
    welcome_back: bool
    message: str = "今日已與主相遇"


class DailyDevotionCompletionResult(BaseModel):
    """`already_completed` means the date was complete before this request, which then changed nothing."""

    note: LessonNote
    encounter: EncounterResult
    already_completed: bool


class RhythmResult(BaseModel):
    current_streak: int
    longest_streak: int
    completed_dates: list[date] = Field(default_factory=list)


class CompletionEligibilityResult(BaseModel):
    """`expires_at` is set only when start evidence decided the answer."""

    date: date
    eligible: bool
    expires_at: datetime | None = None


class DevotionTranslationResult(BaseModel):
    locale_id: UUID
    locale_code: str
    reflect: list[str] = Field(default_factory=list)
    apply: str
    pray: str


class DevotionListItemResult(BaseModel):
    id: UUID
    passage_start: str
    passage_end: str
    status: DevotionStatus


class ReflectionPromptResult(BaseModel):
    locale_id: UUID
    locale_code: str
    prompt: str


class AuthoredReflectionQuestionResult(BaseModel):
    id: UUID
    position: int
    translations: list[ReflectionPromptResult] = Field(default_factory=list)


class DevotionDetailResult(DevotionListItemResult):
    translations: list[DevotionTranslationResult] = Field(default_factory=list)
    questions: list[AuthoredReflectionQuestionResult] = Field(default_factory=list)


class DevotionPageResult(BaseModel):
    page: int
    page_size: int
    total: int
    total_pages: int
    items: list[DevotionListItemResult] = Field(default_factory=list)


class DailyLessonScheduleResult(BaseModel):
    date: date
    devotion_id: UUID | None = None


class DailyLessonScheduleRangeResult(BaseModel):
    items: list[DailyLessonScheduleResult] = Field(default_factory=list)
    scheduled_through: date | None = None
