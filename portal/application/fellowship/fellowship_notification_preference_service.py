"""Per-Fellowship notification preferences (ROO-143).

Each End user sets their own switches for each Fellowship they belong to, keyed by the membership.
Which switches exist depends on the current role (`eligible_categories`); a switch the role no longer
receives keeps its stored value but is hidden and has no effect. This service never reads or writes
Devices, OS push permission, or the daily devotional reminder, and pausing never limits access.
"""

from typing import Optional
from uuid import UUID

from portal.application.fellowship.commands import UpdateNotificationPreferencesCommand
from portal.application.fellowship.results import NotificationCategorySettingResult, NotificationPreferencesResult
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import FellowshipErrorCode, NotificationCategory
from portal.domain.fellowship.entities import FellowshipMember, FellowshipNotificationPreference
from portal.domain.fellowship.notifications import eligible_categories
from portal.domain.fellowship.ports import FellowshipGroupRepositoryPort, FellowshipNotificationPreferenceRepositoryPort, FellowshipRepositoryPort
from portal.exceptions.responses import BadRequestException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class FellowshipNotificationPreferenceService:
    """Members read and change only their own preferences for a Fellowship they currently belong to."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        preference_repository: FellowshipNotificationPreferenceRepositoryPort,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._preference_repository = preference_repository

    async def _require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        caller = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=end_user.id)
        if caller is None or await self._fellowship_repository.get_by_id(fellowship_id) is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        return caller

    async def _preference(self, caller: FellowshipMember) -> FellowshipNotificationPreference:
        stored: Optional[FellowshipNotificationPreference] = await self._preference_repository.get_preference(caller.membership_id)
        return stored or FellowshipNotificationPreference.defaults(caller.membership_id)

    @staticmethod
    def _result(caller: FellowshipMember, preference: FellowshipNotificationPreference) -> NotificationPreferencesResult:
        return NotificationPreferencesResult(
            fellowship_id=caller.fellowship_id,
            paused=preference.paused,
            categories=[
                NotificationCategorySettingResult(category=category.value, enabled=preference.is_enabled(category)) for category in eligible_categories(caller)
            ],
        )

    @distributed_trace()
    async def get_preferences(self, *, auth_user_id: UUID, fellowship_id: UUID) -> NotificationPreferencesResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        return self._result(caller, await self._preference(caller))

    @distributed_trace()
    async def update_preferences(self, *, auth_user_id: UUID, command: UpdateNotificationPreferencesCommand) -> NotificationPreferencesResult:
        """Apply only the given switches; a category the caller's role does not receive is refused, not ignored."""
        # Lock first so the role that gates the switches is read in the same serialized step as the write.
        if not await self._fellowship_repository.lock_fellowship(command.fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        eligible = eligible_categories(caller)
        changes: dict[str, bool] = {}
        for name, enabled in command.categories.items():
            try:
                category = NotificationCategory(name)
            except ValueError as error:
                raise BadRequestException(
                    detail=f"Unknown notification category: {name}", error_code=FellowshipErrorCode.INVALID_NOTIFICATION_CATEGORY.value
                ) from error
            if category not in eligible:
                raise ForbiddenException(
                    detail=f"Your role in this Fellowship does not receive {category.value} notifications",
                    error_code=FellowshipErrorCode.PERMISSION_DENIED.value,
                )
            changes[category.value] = enabled
        if command.paused is not None:
            changes["paused"] = command.paused
        current = await self._preference(caller)
        updated = current.model_copy(update=changes)
        if updated != current:
            await self._preference_repository.save_preference(updated)
        return self._result(caller, updated)
