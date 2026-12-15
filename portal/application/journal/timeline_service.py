"""Mixed Journal timeline reads over Diary entries and Daily devotion responses (ROO-242)."""

from math import ceil
from uuid import UUID

from portal.application.journal.commands import TimelineDatesQuery, TimelineQuery
from portal.application.journal.results import TimelineDatesResult, TimelinePageResult, TimelineRecordResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.journal.constants import TIMELINE_DATES_MAX_DAYS, JournalErrorCode, JournalSource
from portal.domain.journal.entities import TimelineRecord
from portal.domain.journal.ports import JournalTimelineRepositoryPort
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class JournalTimelineService:
    def __init__(self, timeline_repository: JournalTimelineRepositoryPort, end_user_repository: EndUserRepositoryPort) -> None:
        self._repository = timeline_repository
        self._end_user_repository = end_user_repository

    async def _require_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    @staticmethod
    def _to_result(record: TimelineRecord) -> TimelineRecordResult:
        return TimelineRecordResult.model_validate(record.model_dump())

    @distributed_trace()
    async def list_timeline(self, *, auth_user_id: UUID, query: TimelineQuery, locale_id: UUID | None, locale_code: str | None) -> TimelinePageResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        records, total = await self._repository.list_for_user(
            user_id=end_user_id,
            source=query.source,
            record_date=query.date,
            text=(query.text or "").strip() or None,
            locale_id=locale_id,
            locale_code=locale_code,
            page=query.page,
            page_size=query.page_size,
        )
        total_pages = ceil(total / query.page_size) if total > 0 else 0
        return TimelinePageResult(
            items=[self._to_result(record) for record in records], page=query.page, page_size=query.page_size, total=total, total_pages=total_pages
        )

    @distributed_trace()
    async def get_timeline_record(
        self, *, auth_user_id: UUID, source: JournalSource, record_id: UUID, locale_id: UUID | None, locale_code: str | None
    ) -> TimelineRecordResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        record = await self._repository.get_for_user(user_id=end_user_id, source=source, record_id=record_id, locale_id=locale_id, locale_code=locale_code)
        if record is None:
            raise NotFoundException(
                detail="Journal record not found",
                error_code=JournalErrorCode.TIMELINE_RECORD_NOT_FOUND,
                context={"source": source.value, "record_id": str(record_id)},
            )
        return self._to_result(record)

    @distributed_trace()
    async def list_record_dates(self, *, auth_user_id: UUID, query: TimelineDatesQuery) -> TimelineDatesResult:
        span_days = (query.to_date - query.from_date).days + 1
        if span_days < 1 or span_days > TIMELINE_DATES_MAX_DAYS:
            raise BadRequestException(
                detail=f"from must not be after to, and the range must cover at most {TIMELINE_DATES_MAX_DAYS} days",
                error_code=JournalErrorCode.TIMELINE_DATE_RANGE_INVALID,
            )
        end_user_id = await self._require_end_user_id(auth_user_id)
        dates = await self._repository.list_record_dates(user_id=end_user_id, from_date=query.from_date, to_date=query.to_date, source=query.source)
        return TimelineDatesResult(from_date=query.from_date, to_date=query.to_date, dates=dates)
