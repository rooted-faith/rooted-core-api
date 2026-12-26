"""What a Devotion still lacks before readers may receive it (ADR 0011, ADR 0019)."""

from uuid import UUID

from pydantic import BaseModel, Field

from portal.domain.devotion.constants import MAX_REFLECTION_QUESTIONS, MIN_REFLECTION_QUESTIONS
from portal.domain.devotion.entities import Devotion
from portal.domain.locale.entities import Locale


class MissingPrompt(BaseModel):
    question_id: UUID
    position: int
    missing_locales: list[str]


class PublicationGaps(BaseModel):
    question_count: int
    missing_locales: list[str] = Field(default_factory=list)
    missing_prompts: list[MissingPrompt] = Field(default_factory=list)

    @property
    def question_count_in_range(self) -> bool:
        return MIN_REFLECTION_QUESTIONS <= self.question_count <= MAX_REFLECTION_QUESTIONS

    @property
    def is_complete(self) -> bool:
        return self.question_count_in_range and not self.missing_locales and not self.missing_prompts


def find_publication_gaps(devotion: Devotion, active_locales: list[Locale]) -> PublicationGaps:
    """Every active locale needs Apply and Pray, and every question a nonblank prompt in it."""
    translated = {translation.locale_id for translation in devotion.translations}
    missing_prompts = []
    for question in devotion.questions:
        worded = {prompt.locale_id for prompt in question.translations if prompt.prompt.strip()}
        missing = [locale.code for locale in active_locales if locale.id not in worded]
        if missing:
            missing_prompts.append(MissingPrompt(question_id=question.id, position=question.position, missing_locales=missing))
    return PublicationGaps(
        question_count=len(devotion.questions),
        missing_locales=[locale.code for locale in active_locales if locale.id not in translated],
        missing_prompts=missing_prompts,
    )
