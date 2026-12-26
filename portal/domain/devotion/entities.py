from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.bible.entities import BibleVerse
from portal.domain.common.mixins import UUIDModel
from portal.domain.devotion.constants import DevotionStatus


class Passage(BaseModel):
    start: str
    end: str
    ref: str
    verses: list[BibleVerse] = Field(default_factory=list)


class ReflectionQuestion(BaseModel):
    """One ordered prompt of a Devotion, in one locale. The id is the same in every locale."""

    id: UUID
    position: int
    prompt: str


class ScheduledDailyLesson(BaseModel):
    """Daily lesson address and authored text, without Scripture bodies."""

    date: date
    passage_start: str
    passage_end: str
    book_id: UUID | None
    reflect: list[str] | None = None
    questions: list[ReflectionQuestion] = Field(default_factory=list)
    apply: str | None = None
    pray: str | None = None


class AnonymousDailyLesson(BaseModel):
    date: date
    passage: Passage
    locked: list[str] = Field(default_factory=lambda: ["reflect", "apply", "pray", "note"])


class ReflectionAnswer(BaseModel):
    question_id: UUID
    answer: str


class LessonNote(BaseModel):
    id: UUID
    date: date
    body: str | None = None
    reflects: list[str] = Field(default_factory=list)
    answers: list[ReflectionAnswer] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class DailyLesson(BaseModel):
    date: date
    passage: Passage
    reflect: list[str] = Field(default_factory=list)
    questions: list[ReflectionQuestion] = Field(default_factory=list)
    apply: str
    pray: str
    note: LessonNote | None = None
    locked: list[str] = Field(default_factory=list)


class EncounterStreak(BaseModel):
    user_id: UUID
    longest_streak: int
    current_streak_length: int
    last_encounter_date: date | None


class StartEvidence(BaseModel):
    """Server-verified proof that a reader started a Daily lesson on its local date. Carries no private writing."""

    date: date
    time_zone: str
    expires_at: datetime


class DevotionTranslation(BaseModel):
    locale_id: UUID
    locale_code: str
    reflect: list[str] = Field(default_factory=list)
    apply: str
    pray: str


class ReflectionPrompt(BaseModel):
    """The wording of one Reflection question in one locale."""

    locale_id: UUID
    locale_code: str
    prompt: str


class AuthoredReflectionQuestion(BaseModel):
    """A Reflection question as editors manage it: one id and position, with its wording in every translated locale."""

    id: UUID
    position: int
    translations: list[ReflectionPrompt] = Field(default_factory=list)


class Devotion(UUIDModel):
    passage_start: str
    passage_end: str
    status: DevotionStatus
    translations: list[DevotionTranslation] = Field(default_factory=list)
    questions: list[AuthoredReflectionQuestion] = Field(default_factory=list)


class DailyLessonSchedule(BaseModel):
    date: date
    devotion_id: UUID
