"""Deliver committed Fellowship events as localized pushes (ROO-150).

Runs after the change has committed, on its own transaction. Recipients come from the Fellowship's
current memberships, roles, Groups, and publication state at delivery, then each one's per-Fellowship
preferences gate the push. Delivery reuses the push context: Device locales, token lifecycle, the
Notification record, and the gateway. Nothing here can undo or fail the change that caused it.
"""

from typing import Optional
from uuid import UUID

from portal.application.fellowship.notification_copy import fellowship_notification_copy
from portal.application.push.push_service import PushService
from portal.domain.fellowship.entities import FellowshipNotificationPreference, Publication
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationAudience, notification_recipients, push_allowed
from portal.domain.fellowship.ports import (
    FellowshipGroupRepositoryPort,
    FellowshipNotificationPreferenceRepositoryPort,
    FellowshipRepositoryPort,
    PublicationRepositoryPort,
)
from portal.libs.logger import logger
from portal.libs.tracing.distributed_trace import distributed_trace


class FellowshipNotificationDispatcher:
    """Resolve who receives one event, apply their preferences, and hand each recipient to the push service."""

    def __init__(
        self,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        publication_repository: PublicationRepositoryPort,
        preference_repository: FellowshipNotificationPreferenceRepositoryPort,
        push_service: PushService,
    ):
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._publication_repository = publication_repository
        self._preference_repository = preference_repository
        self._push_service = push_service

    async def _recipient_ids(self, event: FellowshipNotificationEvent) -> list[UUID]:
        spec = event.spec
        if spec.audience == NotificationAudience.APPLICANT:
            # Not gated: the applicant had no membership, so no preferences, when they applied.
            return [] if event.subject_user_id is None else [event.subject_user_id]
        members = await self._group_repository.list_members(event.fellowship_id)
        groups = await self._group_repository.list_groups(event.fellowship_id)
        publication: Optional[Publication] = None
        if event.publication_id is not None:
            publication = await self._publication_repository.get_publication(fellowship_id=event.fellowship_id, publication_id=event.publication_id)
        addressed = notification_recipients(event, members, groups=groups, publication=publication)
        stored = {item.membership_id: item for item in await self._preference_repository.list_preferences(event.fellowship_id)}
        return [
            member.user_id
            for member in addressed
            if push_allowed(member, stored.get(member.membership_id) or FellowshipNotificationPreference.defaults(member.membership_id), spec.category)
        ]

    @distributed_trace()
    async def deliver(self, event: FellowshipNotificationEvent) -> list[UUID]:
        """Push the event to every current recipient who allows it; return the End users it was sent to.

        A dissolved Fellowship sends nothing. One recipient's failure is logged and skipped; gateway
        failures are already recorded per Device by the push service and never raise.
        """
        fellowship = await self._fellowship_repository.get_by_id(event.fellowship_id)
        if fellowship is None:
            return []
        copy = fellowship_notification_copy(event, fellowship_name=fellowship.name)
        data = event.push_data()
        sent: list[UUID] = []
        for user_id in await self._recipient_ids(event):
            try:
                await self._push_service.notify(end_user_id=user_id, category=event.type.value, copy=copy, data=data)
            except Exception as error:
                logger.warning(f"Fellowship notification {event.type.value} to End user {user_id} failed: {error}")
                continue
            sent.append(user_id)
        return sent
