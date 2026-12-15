"""Journey review: one week's or month's existing Journal records, read from their canonical sources (ROO-248)."""

from uuid import UUID

from portal.application.journal.commands import JourneyReviewQuery
from portal.application.journal.results import JourneyReviewResult, PrayerProgressResult, TimelineRecordResult
from portal.domain.app.ports import EndUserRepositoryPort, PreferencesRepositoryPort
from portal.domain.journal.constants import JournalSource
from portal.domain.journal.ports import JournalTimelineRepositoryPort, PersonalPrayerRepositoryPort
from portal.domain.journal.review_period import review_period_range
from portal.exceptions.responses import NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class JourneyReviewService:
    def __init__(
        self,
        timeline_repository: JournalTimelineRepositoryPort,
        prayer_repository: PersonalPrayerRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        preferences_repository: PreferencesRepositoryPort,
    ) -> None:
        self._timeline_repository = timeline_repository
        self._prayer_repository = prayer_repository
        self._end_user_repository = end_user_repository
        self._preferences_repository = preferences_repository

    async def _require_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    @distributed_trace()
    async def get_review(self, *, auth_user_id: UUID, query: JourneyReviewQuery, locale_id: UUID | None, locale_code: str | None) -> JourneyReviewResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        preferences = await self._preferences_repository.get_by_user_id(end_user_id)
        if preferences is None:
            raise NotFoundException(detail="Preferences not found")

        from_date, to_date = review_period_range(query.period, query.date, preferences.week_start)
        records = await self._timeline_repository.list_for_user_in_range(
            user_id=end_user_id, from_date=from_date, to_date=to_date, locale_id=locale_id, locale_code=locale_code
        )
        progress = await self._prayer_repository.list_progress_for_user(user_id=end_user_id, from_date=from_date, to_date=to_date)

        def section(source: JournalSource) -> list[TimelineRecordResult]:
            return [TimelineRecordResult.model_validate(record.model_dump()) for record in records if record.source == source]

        return JourneyReviewResult(
            period=query.period,
            from_date=from_date,
            to_date=to_date,
            diaries=section(JournalSource.DIARY),
            devotion_responses=section(JournalSource.DEVOTION),
            prayer_progress=[PrayerProgressResult.model_validate(item.model_dump()) for item in progress],
        )
