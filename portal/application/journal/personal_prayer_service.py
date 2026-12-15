"""Personal prayer use cases: original, dated followups (ROO-245), status history, archive, and deletion (ROO-246).

The original title and body are the starting record and are never rewritten; later writing is added as dated
followups, each of which its author may edit or delete alone. Status changes, archive, and restore are recorded in the
same history and cannot be edited or deleted alone. An archived prayer is read-only until restored.

Every write to a prayer's history locks the prayer row first, so the archived and status checks still hold when the
write lands and a concurrent whole-prayer deletion reads as not found.
"""

from collections.abc import Callable
from datetime import date, datetime, timezone
from math import ceil
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portal.application.journal.commands import (
    AddPrayerFollowupCommand,
    ChangePrayerStatusCommand,
    CreatePersonalPrayerCommand,
    PersonalPrayerListQuery,
    UpdatePrayerFollowupCommand,
)
from portal.application.journal.results import PersonalPrayerPageResult, PersonalPrayerResult, PersonalPrayerSummaryResult, PrayerEventResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.journal.constants import JournalErrorCode
from portal.domain.journal.entities import PersonalPrayer, PersonalPrayerSummary, PrayerEvent
from portal.domain.journal.ports import PersonalPrayerRepositoryPort
from portal.exceptions.responses import BadRequestException, ConflictErrorException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class PersonalPrayerService:
    def __init__(
        self,
        prayer_repository: PersonalPrayerRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._repository = prayer_repository
        self._end_user_repository = end_user_repository
        self._now_provider = now_provider

    async def _require_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id

    def _current_local_date(self, time_zone: str | None) -> date:
        try:
            zone = ZoneInfo(time_zone) if time_zone else None
        except ZoneInfoNotFoundError, ValueError:
            zone = None
        if zone is None:
            raise BadRequestException(detail="X-Timezone must be a valid IANA time zone", error_code=JournalErrorCode.INVALID_TIME_ZONE)
        return self._now_provider().astimezone(zone).date()

    @staticmethod
    def _clean_required_text(value: str | None, *, detail: str, error_code: JournalErrorCode) -> str:
        stripped = (value or "").strip()
        if not stripped:
            raise BadRequestException(detail=detail, error_code=error_code)
        return stripped

    @classmethod
    def _clean_title(cls, title: str | None) -> str:
        return cls._clean_required_text(title, detail="Prayer title must not be empty", error_code=JournalErrorCode.PRAYER_TITLE_REQUIRED)

    @classmethod
    def _clean_body(cls, body: str | None) -> str:
        return cls._clean_required_text(body, detail="Prayer body must not be empty", error_code=JournalErrorCode.PRAYER_BODY_REQUIRED)

    @classmethod
    def _clean_followup_body(cls, body: str | None) -> str:
        return cls._clean_required_text(body, detail="Prayer followup must not be empty", error_code=JournalErrorCode.PRAYER_FOLLOWUP_BODY_REQUIRED)

    @staticmethod
    def _prayer_not_found(prayer_id: UUID) -> NotFoundException:
        return NotFoundException(detail="Prayer not found", error_code=JournalErrorCode.PRAYER_NOT_FOUND, context={"prayer_id": str(prayer_id)})

    @staticmethod
    def _followup_not_found(prayer_id: UUID, followup_id: UUID) -> NotFoundException:
        return NotFoundException(
            detail="Prayer followup not found",
            error_code=JournalErrorCode.PRAYER_FOLLOWUP_NOT_FOUND,
            context={"prayer_id": str(prayer_id), "followup_id": str(followup_id)},
        )

    @staticmethod
    def _require_unarchived(prayer: PersonalPrayer) -> None:
        if prayer.is_archived:
            raise ConflictErrorException(
                detail="This prayer is archived; restore it before changing it",
                error_code=JournalErrorCode.PRAYER_ARCHIVED,
                context={"prayer_id": str(prayer.id)},
            )

    async def _lock_prayer(self, *, end_user_id: UUID, prayer_id: UUID) -> PersonalPrayer:
        prayer = await self._repository.lock_for_user(user_id=end_user_id, prayer_id=prayer_id)
        if prayer is None:
            raise self._prayer_not_found(prayer_id)
        return prayer

    async def _lock_for_followup_change(self, *, end_user_id: UUID, prayer_id: UUID, followup_id: UUID) -> None:
        prayer = await self._repository.lock_for_user(user_id=end_user_id, prayer_id=prayer_id)
        if prayer is None:
            raise self._followup_not_found(prayer_id, followup_id)
        self._require_unarchived(prayer)

    async def _with_history(self, prayer_id: UUID, prayer: PersonalPrayer | None) -> PersonalPrayerResult:
        if prayer is None:
            raise self._prayer_not_found(prayer_id)
        events = await self._repository.list_events_for_user(user_id=prayer.user_id, prayer_id=prayer.id)
        return self._prayer_result(prayer, events)

    @staticmethod
    def _event_result(event: PrayerEvent) -> PrayerEventResult:
        return PrayerEventResult(
            id=event.id,
            kind=event.kind,
            date=event.date,
            body=event.body,
            from_status=event.from_status,
            to_status=event.to_status,
            created_at=event.created_at,
            updated_at=event.updated_at,
        )

    @classmethod
    def _prayer_result(cls, prayer: PersonalPrayer, events: list[PrayerEvent]) -> PersonalPrayerResult:
        return PersonalPrayerResult(
            id=prayer.id,
            date=prayer.date,
            title=prayer.title,
            body=prayer.body,
            status=prayer.status,
            archived_at=prayer.archived_at,
            created_at=prayer.created_at,
            updated_at=prayer.updated_at,
            events=[cls._event_result(event) for event in events],
        )

    @classmethod
    def _summary_result(cls, summary: PersonalPrayerSummary) -> PersonalPrayerSummaryResult:
        return PersonalPrayerSummaryResult(
            id=summary.id,
            date=summary.date,
            title=summary.title,
            body=summary.body,
            status=summary.status,
            archived_at=summary.archived_at,
            created_at=summary.created_at,
            updated_at=summary.updated_at,
            last_activity_at=summary.last_activity_at,
            followup_count=summary.followup_count,
            latest_event=cls._event_result(summary.latest_event) if summary.latest_event is not None else None,
        )

    @distributed_trace()
    async def create_prayer(self, *, auth_user_id: UUID, command: CreatePersonalPrayerCommand, time_zone: str | None) -> PersonalPrayerResult:
        prayer_date = self._current_local_date(time_zone)
        title = self._clean_title(command.title)
        body = self._clean_body(command.body)
        end_user_id = await self._require_end_user_id(auth_user_id)
        prayer = await self._repository.create(user_id=end_user_id, prayer_date=prayer_date, title=title, body=body)
        return self._prayer_result(prayer, [])

    @distributed_trace()
    async def list_prayers(self, *, auth_user_id: UUID, query: PersonalPrayerListQuery) -> PersonalPrayerPageResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        summaries, total = await self._repository.list_for_user(
            user_id=end_user_id, prayer_filter=query.prayer_filter, page=query.page, page_size=query.page_size
        )
        total_pages = ceil(total / query.page_size) if total > 0 else 0
        return PersonalPrayerPageResult(
            items=[self._summary_result(summary) for summary in summaries], page=query.page, page_size=query.page_size, total=total, total_pages=total_pages
        )

    @distributed_trace()
    async def get_prayer(self, *, auth_user_id: UUID, prayer_id: UUID) -> PersonalPrayerResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        prayer = await self._repository.get_for_user(user_id=end_user_id, prayer_id=prayer_id)
        return await self._with_history(prayer_id, prayer)

    @distributed_trace()
    async def delete_prayer(self, *, auth_user_id: UUID, prayer_id: UUID) -> None:
        end_user_id = await self._require_end_user_id(auth_user_id)
        if not await self._repository.delete_for_user(user_id=end_user_id, prayer_id=prayer_id):
            raise self._prayer_not_found(prayer_id)

    @distributed_trace()
    async def change_status(self, *, auth_user_id: UUID, prayer_id: UUID, command: ChangePrayerStatusCommand, time_zone: str | None) -> PersonalPrayerResult:
        event_date = self._current_local_date(time_zone)
        explanation = (command.body or "").strip() or None
        end_user_id = await self._require_end_user_id(auth_user_id)
        prayer = await self._lock_prayer(end_user_id=end_user_id, prayer_id=prayer_id)
        self._require_unarchived(prayer)
        if command.status != prayer.status:
            prayer = await self._repository.change_status_for_user(
                user_id=end_user_id, prayer_id=prayer_id, from_status=prayer.status, to_status=command.status, event_date=event_date, body=explanation
            )
        return await self._with_history(prayer_id, prayer)

    @distributed_trace()
    async def archive_prayer(self, *, auth_user_id: UUID, prayer_id: UUID, time_zone: str | None) -> PersonalPrayerResult:
        event_date = self._current_local_date(time_zone)
        end_user_id = await self._require_end_user_id(auth_user_id)
        prayer = await self._lock_prayer(end_user_id=end_user_id, prayer_id=prayer_id)
        if not prayer.is_archived:
            prayer = await self._repository.archive_for_user(user_id=end_user_id, prayer_id=prayer_id, event_date=event_date)
        return await self._with_history(prayer_id, prayer)

    @distributed_trace()
    async def restore_prayer(self, *, auth_user_id: UUID, prayer_id: UUID, time_zone: str | None) -> PersonalPrayerResult:
        event_date = self._current_local_date(time_zone)
        end_user_id = await self._require_end_user_id(auth_user_id)
        prayer = await self._lock_prayer(end_user_id=end_user_id, prayer_id=prayer_id)
        if prayer.is_archived:
            prayer = await self._repository.restore_for_user(user_id=end_user_id, prayer_id=prayer_id, event_date=event_date)
        return await self._with_history(prayer_id, prayer)

    @distributed_trace()
    async def add_followup(self, *, auth_user_id: UUID, prayer_id: UUID, command: AddPrayerFollowupCommand, time_zone: str | None) -> PrayerEventResult:
        event_date = self._current_local_date(time_zone)
        body = self._clean_followup_body(command.body)
        end_user_id = await self._require_end_user_id(auth_user_id)
        self._require_unarchived(await self._lock_prayer(end_user_id=end_user_id, prayer_id=prayer_id))
        event = await self._repository.add_followup_for_user(user_id=end_user_id, prayer_id=prayer_id, event_date=event_date, body=body)
        if event is None:
            raise self._prayer_not_found(prayer_id)
        return self._event_result(event)

    @distributed_trace()
    async def update_followup(self, *, auth_user_id: UUID, prayer_id: UUID, followup_id: UUID, command: UpdatePrayerFollowupCommand) -> PrayerEventResult:
        body = self._clean_followup_body(command.body)
        end_user_id = await self._require_end_user_id(auth_user_id)
        await self._lock_for_followup_change(end_user_id=end_user_id, prayer_id=prayer_id, followup_id=followup_id)
        event = await self._repository.update_followup_for_user(user_id=end_user_id, prayer_id=prayer_id, followup_id=followup_id, body=body)
        if event is None:
            raise self._followup_not_found(prayer_id, followup_id)
        return self._event_result(event)

    @distributed_trace()
    async def delete_followup(self, *, auth_user_id: UUID, prayer_id: UUID, followup_id: UUID) -> None:
        end_user_id = await self._require_end_user_id(auth_user_id)
        await self._lock_for_followup_change(end_user_id=end_user_id, prayer_id=prayer_id, followup_id=followup_id)
        deleted = await self._repository.delete_followup_for_user(user_id=end_user_id, prayer_id=prayer_id, followup_id=followup_id)
        if not deleted:
            raise self._followup_not_found(prayer_id, followup_id)
