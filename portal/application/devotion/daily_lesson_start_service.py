"""
Start a Daily devotion and decide whether it can still be completed (ADR 0020).
"""

from collections.abc import Callable
from datetime import date, datetime, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from portal.application.devotion.results import CompletionEligibilityResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.devotion.constants import DevotionErrorCode
from portal.domain.devotion.entities import StartEvidence
from portal.domain.devotion.grace_period import grace_period_end, has_ended_in_every_zone, parse_time_zone
from portal.domain.devotion.ports import StartEvidenceStorePort, StartEvidenceUnavailableError
from portal.exceptions.responses import BadRequestException, ServiceUnavailableException, UnauthorizedException
from portal.libs.decorators.sentry_tracer import distributed_trace


class DailyLessonStartService:
    def __init__(
        self,
        start_evidence_store: StartEvidenceStorePort,
        end_user_repository: EndUserRepositoryPort,
        now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self._store = start_evidence_store
        self._end_user_repository = end_user_repository
        self._now_provider = now_provider

    @distributed_trace()
    async def start(self, *, auth_user_id: UUID, lesson_date: date, time_zone: str | None) -> StartEvidence:
        """Record a start on the reader's current local date. While earlier evidence for the date is live, it is kept unchanged."""
        zone = self._zone_or_raise(time_zone)
        now = self._now_provider()
        if lesson_date != now.astimezone(zone).date():
            raise BadRequestException(
                detail="A Daily devotion can only be started on the caller's current local date", error_code=DevotionErrorCode.LESSON_START_DATE_NOT_TODAY
            )
        user_id = await self._get_end_user_id(auth_user_id)
        evidence = StartEvidence(date=lesson_date, time_zone=zone.key, expires_at=grace_period_end(lesson_date, zone))
        try:
            return await self._store.keep_live_or_save(user_id, evidence, now)
        except StartEvidenceUnavailableError as exc:
            raise self._unavailable() from exc

    @distributed_trace()
    async def get_completion_eligibility(self, *, auth_user_id: UUID, lesson_date: date, time_zone: str | None) -> CompletionEligibilityResult:
        """
        Whether time still allows a first completion. The current local date needs no evidence, so Redis is not read for it.
        Any other date needs live evidence; raises ServiceUnavailableException when Redis cannot tell.
        """
        zone = self._zone_or_raise(time_zone)
        user_id = await self._get_end_user_id(auth_user_id)
        return await self.decide_eligibility(user_id, lesson_date, zone)

    @distributed_trace()
    async def decide_eligibility(self, user_id: UUID, lesson_date: date, zone: ZoneInfo) -> CompletionEligibilityResult:
        """`get_completion_eligibility` for an End user already resolved, at the caller's zone."""
        now = self._now_provider()
        if lesson_date == now.astimezone(zone).date():
            return CompletionEligibilityResult(date=lesson_date, eligible=True)
        if has_ended_in_every_zone(lesson_date, now):
            return CompletionEligibilityResult(date=lesson_date, eligible=False)
        try:
            evidence = await self._store.get(user_id, lesson_date)
        except StartEvidenceUnavailableError as exc:
            raise self._unavailable() from exc
        if evidence is None or now >= evidence.expires_at:
            return CompletionEligibilityResult(date=lesson_date, eligible=False)
        return CompletionEligibilityResult(date=lesson_date, eligible=True, expires_at=evidence.expires_at)

    @staticmethod
    def _zone_or_raise(time_zone: str | None) -> ZoneInfo:
        zone = parse_time_zone(time_zone)
        if zone is None:
            raise BadRequestException(detail="X-Timezone must be a valid IANA time zone", error_code=DevotionErrorCode.INVALID_TIME_ZONE)
        return zone

    @staticmethod
    def _unavailable() -> ServiceUnavailableException:
        return ServiceUnavailableException(detail="Start evidence is temporarily unavailable", error_code=DevotionErrorCode.START_EVIDENCE_UNAVAILABLE)

    async def _get_end_user_id(self, auth_user_id: UUID) -> UUID:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user.id
