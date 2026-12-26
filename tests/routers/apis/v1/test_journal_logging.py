"""Private Journal writing must never reach the request log, in bodies, responses, or search text."""

from collections.abc import Callable
from datetime import date, datetime, timezone
from types import ModuleType
from uuid import uuid4

import pytest
from dependency_injector import providers
from fastapi import FastAPI
from fastapi.testclient import TestClient

from portal.application.journal.results import JourneyReviewResult, TimelinePageResult, TimelineRecordResult
from portal.container import Container
from portal.domain.journal.constants import JournalSource, ReviewPeriod
from portal.libs.contexts.user_context import UserContext
from portal.libs.logger import logger
from portal.routers.apis.v1 import journal_review, journal_timeline
from tests.application.journal.test_diary_service import ALICE_AUTH_ID
from tests.routers.apis.v1 import test_journal_diaries, test_journal_prayers

NOW = datetime(2026, 9, 9, 12, tzinfo=timezone.utc)
RECORD = TimelineRecordResult(
    source=JournalSource.DEVOTION, id=uuid4(), date=date(2026, 9, 9), body="Secret note", reflects=["Secret answer"], created_at=NOW, updated_at=NOW
)


class StubReadService:
    async def list_timeline(self, **_kwargs) -> TimelinePageResult:
        return TimelinePageResult(items=[RECORD], page=0, page_size=20, total=1, total_pages=1)

    async def get_review(self, **_kwargs) -> JourneyReviewResult:
        return JourneyReviewResult(
            period=ReviewPeriod.WEEK, from_date=RECORD.date, to_date=RECORD.date, diaries=[], devotion_responses=[RECORD], prayer_progress=[]
        )


def _assert_only_metadata_is_logged(caplog: pytest.LogCaptureFixture, path: str) -> None:
    # The test client logs its own request URL, which is not the server's log.
    log = " ".join(record.getMessage() for record in caplog.records if record.name == logger.name)
    assert path in log
    assert "secret" not in log.lower()


@pytest.mark.parametrize(
    ("make_client", "path"), [(test_journal_diaries._make_client, "/api/v1/journal/diaries"), (test_journal_prayers._make_client, "/api/v1/journal/prayers")]
)
def test_diary_and_prayer_text_is_not_logged(monkeypatch, caplog, make_client: Callable, path: str) -> None:
    client, container, clock, set_actor = make_client(monkeypatch)
    set_actor(ALICE_AUTH_ID)
    body = {"title": "Secret title", "body": "Secret body"}
    if path.endswith("diaries"):
        body["date"] = str(clock[0].date())
    try:
        with caplog.at_level("DEBUG"):
            created = client.post(path, json=body, headers={"X-Timezone": "UTC"})
            listed = client.get(path)
    finally:
        container.unwire()

    assert created.status_code == 201, created.text
    assert "Secret title" in listed.text
    _assert_only_metadata_is_logged(caplog, path)


@pytest.mark.parametrize(
    ("module", "provider", "path", "params"),
    [
        (journal_timeline, "journal_timeline_service", "/journal/timeline", {"q": "secret search"}),
        (journal_review, "journey_review_service", "/journal/review", {"date": "2026-09-09"}),
    ],
)
def test_timeline_and_review_records_are_not_logged(monkeypatch, caplog, module: ModuleType, provider: str, path: str, params: dict[str, str]) -> None:
    container = Container()
    container.wire(modules=[module.__name__])
    getattr(container, provider).override(providers.Object(StubReadService()))
    monkeypatch.setattr(module, "get_user_context", lambda: UserContext(user_id=ALICE_AUTH_ID))
    app = FastAPI()
    app.include_router(module.router, prefix="/journal")
    try:
        with caplog.at_level("DEBUG"):
            response = TestClient(app).get(path, params=params)
    finally:
        container.unwire()

    assert response.status_code == 200, response.text
    assert "Secret answer" in response.text
    _assert_only_metadata_is_logged(caplog, path)
