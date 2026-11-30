"""Run work deferred until after a request committed, on its own Session (ROO-150).

The request has already answered by then, so nothing here can turn a committed change into a
reported failure. Each callback commits on its own; one that fails is rolled back and logged, and
the rest still run.
"""

import asyncio
from typing import Callable, Optional

from portal.libs.contexts.post_commit_context import PostCommitCallback
from portal.libs.contexts.request_session_context import reset_request_session, set_request_session
from portal.libs.database import Session
from portal.libs.logger import logger

# Strong references: the event loop only keeps weak ones to running tasks.
_running: set[asyncio.Task] = set()


async def run_after_commit(callbacks: list[PostCommitCallback], session_factory: Callable[[], Session]) -> None:
    session = session_factory()
    # Request-scoped repositories resolve this Session while the callbacks run.
    token = set_request_session(session)
    try:
        for callback in callbacks:
            try:
                await callback()
                await session.commit()
            except Exception as error:
                logger.error(f"Post-commit work failed: {error}", exc_info=True)
                try:
                    await session.rollback()
                except Exception as rollback_error:
                    logger.warning(f"Post-commit rollback failed: {rollback_error}")
    finally:
        try:
            await session.close()
        finally:
            reset_request_session(token)


def schedule_after_commit(callbacks: list[PostCommitCallback], session_factory: Callable[[], Session]) -> Optional[asyncio.Task]:
    """Start `run_after_commit` in the background; the response does not wait for push delivery."""
    if not callbacks:
        return None
    task = asyncio.create_task(run_after_commit(callbacks, session_factory))
    _running.add(task)
    task.add_done_callback(_running.discard)
    return task


async def drain_after_commit() -> None:
    """Wait for every scheduled run to finish (tests and shutdown)."""
    while _running:
        await asyncio.gather(*list(_running), return_exceptions=True)
