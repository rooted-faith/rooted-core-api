"""Private diary use cases (ROO-241)."""

from collections.abc import Callable
from datetime import date, datetime, timezone
from math import ceil
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from portal.application.journal.commands import CreateDiaryCommand, DiaryListQuery, UpdateDiaryCommand
from portal.application.journal.results import DiaryPageResult, DiaryResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.journal.constants import JournalErrorCode
from portal.domain.journal.entities import DiaryEntry
from portal.domain.journal.ports import DiaryRepositoryPort
from portal.exceptions.responses import BadRequestException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class DiaryService:
    def __init__(
        self,
        diary_repository: DiaryRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._repository = diary_repository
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
        return cls._clean_required_text(title, detail="Diary title must not be empty", error_code=JournalErrorCode.DIARY_TITLE_REQUIRED)

    @classmethod
    def _clean_body(cls, body: str | None) -> str:
        return cls._clean_required_text(body, detail="Diary body must not be empty", error_code=JournalErrorCode.DIARY_BODY_REQUIRED)

    @staticmethod
    def _to_result(entry: DiaryEntry) -> DiaryResult:
        return DiaryResult(id=entry.id, date=entry.date, title=entry.title, body=entry.body, created_at=entry.created_at, updated_at=entry.updated_at)

    @distributed_trace()
    async def create_diary(self, *, auth_user_id: UUID, command: CreateDiaryCommand, time_zone: str | None) -> DiaryResult:
        current_local_date = self._current_local_date(time_zone)
        entry_date = command.date if command.date is not None else current_local_date
        if entry_date > current_local_date:
            raise BadRequestException(detail="Diary date cannot be in the future", error_code=JournalErrorCode.DIARY_DATE_IN_FUTURE)
        title = self._clean_title(command.title)
        body = self._clean_body(command.body)
        end_user_id = await self._require_end_user_id(auth_user_id)
        entry = await self._repository.create(user_id=end_user_id, entry_date=entry_date, title=title, body=body)
        return self._to_result(entry)

    @distributed_trace()
    async def list_diaries(self, *, auth_user_id: UUID, query: DiaryListQuery) -> DiaryPageResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        entries, total = await self._repository.list_for_user(user_id=end_user_id, page=query.page, page_size=query.page_size)
        total_pages = ceil(total / query.page_size) if total > 0 else 0
        return DiaryPageResult(
            items=[self._to_result(entry) for entry in entries], page=query.page, page_size=query.page_size, total=total, total_pages=total_pages
        )

    @distributed_trace()
    async def get_diary(self, *, auth_user_id: UUID, diary_id: UUID) -> DiaryResult:
        end_user_id = await self._require_end_user_id(auth_user_id)
        entry = await self._repository.get_for_user(user_id=end_user_id, diary_id=diary_id)
        if entry is None:
            raise NotFoundException(detail="Diary not found", error_code=JournalErrorCode.DIARY_NOT_FOUND, context={"diary_id": str(diary_id)})
        return self._to_result(entry)

    @distributed_trace()
    async def update_diary(self, *, auth_user_id: UUID, diary_id: UUID, command: UpdateDiaryCommand, time_zone: str | None) -> DiaryResult:
        updatable = command.fields_set & {"title", "body", "date"}
        if not updatable:
            raise BadRequestException(detail="At least one of title, body, or date must be provided", error_code=JournalErrorCode.DIARY_UPDATE_EMPTY)

        end_user_id = await self._require_end_user_id(auth_user_id)
        existing = await self._repository.get_for_user(user_id=end_user_id, diary_id=diary_id)
        if existing is None:
            raise NotFoundException(detail="Diary not found", error_code=JournalErrorCode.DIARY_NOT_FOUND, context={"diary_id": str(diary_id)})

        new_title = self._clean_title(command.title) if "title" in updatable else existing.title
        new_body = self._clean_body(command.body) if "body" in updatable else existing.body
        if "date" in updatable:
            if command.date is None:
                raise BadRequestException(detail="Diary date cannot be null", error_code=JournalErrorCode.DIARY_DATE_REQUIRED)
            current_local_date = self._current_local_date(time_zone)
            if command.date > current_local_date:
                raise BadRequestException(detail="Diary date cannot be in the future", error_code=JournalErrorCode.DIARY_DATE_IN_FUTURE)
            new_date = command.date
        else:
            new_date = existing.date

        updated = await self._repository.update_for_user(user_id=end_user_id, diary_id=diary_id, title=new_title, body=new_body, entry_date=new_date)
        if updated is None:
            raise NotFoundException(detail="Diary not found", error_code=JournalErrorCode.DIARY_NOT_FOUND, context={"diary_id": str(diary_id)})
        return self._to_result(updated)

    @distributed_trace()
    async def delete_diary(self, *, auth_user_id: UUID, diary_id: UUID) -> None:
        end_user_id = await self._require_end_user_id(auth_user_id)
        deleted = await self._repository.delete_for_user(user_id=end_user_id, diary_id=diary_id)
        if not deleted:
            raise NotFoundException(detail="Diary not found", error_code=JournalErrorCode.DIARY_NOT_FOUND, context={"diary_id": str(diary_id)})
