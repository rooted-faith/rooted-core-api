"""Work deferred until the request's transaction has committed (ROO-150).

`CoreRequestMiddleware` opens one queue per request. Code running inside the request defers a
callback with `defer_until_commit`; the middleware hands the queue to `run_after_commit` only once
the commit succeeded and the response is not an error, so a refused or rolled-back change never
triggers its side effects.
"""

from contextvars import ContextVar, Token
from typing import Awaitable, Callable, Optional

PostCommitCallback = Callable[[], Awaitable[None]]

_post_commit_ctx: ContextVar[Optional[list[PostCommitCallback]]] = ContextVar("post_commit_ctx", default=None)


def open_post_commit_queue() -> Token:
    return _post_commit_ctx.set([])


def defer_until_commit(callback: PostCommitCallback) -> bool:
    """Queue `callback` for after the commit. Returns False when no request transaction is open (it is not queued)."""
    queue = _post_commit_ctx.get()
    if queue is None:
        return False
    queue.append(callback)
    return True


def pending_post_commit() -> list[PostCommitCallback]:
    return list(_post_commit_ctx.get() or [])


def reset_post_commit_queue(token: Token) -> None:
    _post_commit_ctx.reset(token)
