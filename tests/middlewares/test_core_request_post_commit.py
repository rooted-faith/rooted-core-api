"""CoreRequestMiddleware starts deferred side effects (Fellowship pushes) only after a successful commit (ROO-150)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient

from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.infrastructure.events.post_commit_notification_publisher import PostCommitFellowshipNotificationPublisher
from portal.libs.contexts.post_commit_context import defer_until_commit
from portal.libs.contexts.request_session_context import get_request_session
from portal.libs.database.post_commit import drain_after_commit
from portal.middlewares.core_request import CoreRequestMiddleware


class _Session:
    def __init__(self, name: str, log: list[str]):
        self.name, self.log = name, log

    async def commit(self) -> None:
        self.log.append(f"{self.name}:commit")

    async def rollback(self, lock: bool = True) -> None:
        self.log.append(f"{self.name}:rollback")

    async def close(self) -> None:
        self.log.append(f"{self.name}:close")


class _Container:
    def __init__(self, log: list[str]):
        self.log = log
        self.opened = 0

    def db_session(self) -> _Session:
        self.opened += 1
        return _Session("request" if self.opened == 1 else f"after{self.opened - 1}", self.log)


def _app(log: list[str]) -> FastAPI:
    app = FastAPI()
    app.container = _Container(log)
    app.add_middleware(CoreRequestMiddleware)

    def defer(label: str, *, fail: bool = False) -> None:
        async def callback() -> None:
            log.append(f"{label} on {get_request_session().name}")
            if fail:
                raise RuntimeError("gateway down")

        defer_until_commit(callback)

    @app.post("/ok")
    async def ok():
        defer("push")
        return {"ok": True}

    @app.post("/failing-push")
    async def failing_push():
        defer("first", fail=True)
        defer("second")
        return {"ok": True}

    @app.post("/refused")
    async def refused():
        defer("push")
        return JSONResponse(status_code=409, content={"errorCode": "FELLOWSHIP_APPLICATION_NOT_PENDING"})

    @app.post("/crash")
    async def crash():
        defer("push")
        raise RuntimeError("boom")

    return app


@pytest.fixture(autouse=True)
def _stub_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _locale_detector(self, accept_language):
        return "en", None, ["en"]

    monkeypatch.setattr(CoreRequestMiddleware, "locale_detector", _locale_detector)


async def _post(app: FastAPI, path: str):
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
        response = await client.post(path)
    await drain_after_commit()
    return response


@pytest.mark.asyncio
async def test_deferred_work_runs_after_the_commit_on_its_own_session() -> None:
    log: list[str] = []

    response = await _post(_app(log), "/ok")

    assert response.status_code == 200
    assert log.index("request:commit") < log.index("push on after1")
    assert log[-2:] == ["after1:commit", "after1:close"]


@pytest.mark.asyncio
async def test_a_failing_side_effect_is_rolled_back_alone_and_never_reaches_the_response() -> None:
    log: list[str] = []

    response = await _post(_app(log), "/failing-push")

    assert response.status_code == 200
    after = [entry for entry in log if "after1" in entry]
    assert after == ["first on after1", "after1:rollback", "second on after1", "after1:commit", "after1:close"]


@pytest.mark.asyncio
async def test_an_error_response_or_a_rolled_back_request_starts_nothing() -> None:
    refused: list[str] = []
    crashed: list[str] = []

    assert (await _post(_app(refused), "/refused")).status_code == 409
    assert (await _post(_app(crashed), "/crash")).status_code == 500

    assert refused == ["request:commit", "request:close"]
    assert crashed == ["request:rollback", "request:close"]


def test_publishing_outside_a_request_queues_nothing() -> None:
    delivered: list = []

    class _Dispatcher:
        async def deliver(self, event) -> None:
            delivered.append(event)

    publisher = PostCommitFellowshipNotificationPublisher(dispatcher_factory=_Dispatcher)
    publisher.publish(FellowshipNotificationEvent(type=NotificationType.APPLICATION_SUBMITTED, fellowship_id=uuid4()))

    assert delivered == []


def test_the_container_wires_services_to_the_post_commit_publisher_and_a_real_dispatcher() -> None:
    from portal.application.fellowship.fellowship_notification_dispatcher import FellowshipNotificationDispatcher
    from portal.container import Container

    app = Container().app
    for service in (
        app.fellowship_admission_service(),
        app.fellowship_group_service(),
        app.fellowship_publication_service(),
        app.fellowship_care_service(),
        app.account_deletion_service(),
    ):
        assert isinstance(service._notifications, PostCommitFellowshipNotificationPublisher)
    # Built only when delivery runs, so its repositories resolve the post-commit Session.
    assert isinstance(app.fellowship_notification_publisher()._dispatcher_factory(), FellowshipNotificationDispatcher)
