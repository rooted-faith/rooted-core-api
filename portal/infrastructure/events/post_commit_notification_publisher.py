"""Fellowship notification publisher that delivers only after the request commits (ROO-150)."""

from typing import Callable

from portal.application.fellowship.fellowship_notification_dispatcher import FellowshipNotificationDispatcher
from portal.domain.fellowship.notifications import FellowshipNotificationEvent
from portal.libs.contexts.post_commit_context import defer_until_commit
from portal.libs.logger import logger


class PostCommitFellowshipNotificationPublisher:
    """Satisfies `FellowshipNotificationPublisherPort` by queueing delivery on the request's post-commit queue.

    The dispatcher is built when delivery runs, so its repositories use the post-commit Session and read
    the state that committed.
    """

    def __init__(self, dispatcher_factory: Callable[[], FellowshipNotificationDispatcher]):
        self._dispatcher_factory = dispatcher_factory

    def publish(self, event: FellowshipNotificationEvent) -> None:
        async def deliver() -> None:
            await self._dispatcher_factory().deliver(event)

        if not defer_until_commit(deliver):
            logger.warning(f"Fellowship notification {event.type.value} dropped: no request transaction to wait for")
