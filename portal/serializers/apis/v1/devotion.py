from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.serializers.apis.v1.bible import BibleVerse


class PassageResponse(BaseModel):
    start: str
    end: str
    ref: str
    verses: list[BibleVerse] = Field(default_factory=list)


class AnonymousDailyLessonResponse(BaseModel):
    date: date
    passage: PassageResponse
    locked: list[str] = Field(default_factory=list)


class LessonNoteUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date
    body: str | None = None
    reflects: list[str | None] = Field(default_factory=list)


class ReflectionAnswerUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str | None


class LessonNoteBodyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str | None


class ReflectionAnswerResponse(BaseModel):
    question_id: UUID = Field(serialization_alias="questionId")
    answer: str


class LessonNoteResponse(BaseModel):
    id: UUID
    date: date
    body: str | None = None
    reflects: list[str] = Field(default_factory=list)
    answers: list[ReflectionAnswerResponse] = Field(default_factory=list)
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class ReflectionQuestionResponse(BaseModel):
    id: UUID
    position: int
    prompt: str


class DailyLessonResponse(BaseModel):
    date: date
    passage: PassageResponse
    reflect: list[str] = Field(default_factory=list)
    questions: list[ReflectionQuestionResponse] = Field(default_factory=list)
    apply: str
    pray: str
    note: LessonNoteResponse | None = None
    locked: list[str] = Field(default_factory=list)


class EncounterRequest(BaseModel):
    date: date


class EncounterResponse(BaseModel):
    date: date
    current_streak: int = Field(serialization_alias="currentStreak")
    longest_streak: int = Field(serialization_alias="longestStreak")
    welcome_back: bool = Field(serialization_alias="welcomeBack")
    message: str


class ReflectionAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: UUID
    answer: str | None = None


class DailyDevotionCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str | None = None
    answers: list[ReflectionAnswerRequest] = Field(default_factory=list)


class DailyDevotionCompletionResponse(BaseModel):
    note: LessonNoteResponse
    encounter: EncounterResponse
    already_completed: bool = Field(serialization_alias="alreadyCompleted")


class LessonStartResponse(BaseModel):
    date: date
    time_zone: str = Field(serialization_alias="timeZone")
    expires_at: datetime = Field(serialization_alias="expiresAt")


class CompletionEligibilityResponse(BaseModel):
    date: date
    eligible: bool
    expires_at: datetime | None = Field(default=None, serialization_alias="expiresAt")


class RhythmResponse(BaseModel):
    current_streak: int = Field(serialization_alias="currentStreak")
    longest_streak: int = Field(serialization_alias="longestStreak")
    completed_dates: list[date] = Field(default_factory=list, serialization_alias="completedDates")
