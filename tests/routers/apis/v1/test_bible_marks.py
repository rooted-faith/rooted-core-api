"""Authenticated HTTP contract for /api/v1/bible marks, through the real VerseMarkService (ROO-258)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from dependency_injector import providers
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from portal.application.bible.verse_mark_service import VerseMarkService
from portal.container import Container
from portal.domain.bible.constants import VerseMarkKind
from portal.exceptions.api_error_response import api_exception_response
from portal.exceptions.responses import ApiBaseException
from portal.libs.contexts.user_context import UserContext
from portal.routers.apis.v1 import bible_marks as bible_marks_router_module
from portal.routers.apis.v1.bible_marks import router
from tests.application.bible.verse_mark_stubs import StubBibleCatalog, StubVerseMarkRepository
from tests.application.journal.test_diary_service import ALICE_AUTH_ID, ALICE_END_USER_ID, BOB_AUTH_ID, StubEndUserRepository

BASE = "/api/v1/bible"
VERSE = {"youversion_bible_id": "1392", "passage_id": "JHN.3.16"}
CHAPTER = {"youversion_bible_id": "1392", "book_code": "JHN", "chapter": 3}
START = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)


class MarksApi:
    def __init__(self, monkeypatch) -> None:
        self.now = START
        self.actor: UUID | None = ALICE_AUTH_ID
        catalog = StubBibleCatalog()
        self.repository = StubVerseMarkRepository(catalog)
        service = VerseMarkService(
            mark_repository=self.repository, bible_repository=catalog, end_user_repository=StubEndUserRepository(), now_provider=lambda: self.now
        )
        self.container = Container()
        self.container.wire(modules=["portal.routers.apis.v1.bible_marks"])
        self.container.verse_mark_service.override(providers.Object(service))
        monkeypatch.setattr(bible_marks_router_module, "get_user_context", lambda: UserContext(user_id=self.actor) if self.actor is not None else None)

        app = FastAPI()

        @app.exception_handler(ApiBaseException)
        async def _handle_api_error(request: Request, exc: ApiBaseException):
            return api_exception_response(request, exc)

        app.include_router(router, prefix=BASE)
        self.client = TestClient(app)

    def close(self) -> None:
        self.container.verse_mark_service.reset_override()
        self.container.unwire()

    def wait(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def bookmark(self, **verse):
        return self.client.put(f"{BASE}/bookmarks", json=VERSE | verse)

    def highlight(self, color: str, **verse):
        return self.client.put(f"{BASE}/highlights", json=VERSE | verse | {"color": color})

    def remove(self, collection: str, **verse):
        return self.client.delete(f"{BASE}/{collection}", params=VERSE | verse)

    def restore(self, receipt_id):
        return self.client.post(f"{BASE}/marks/restore", json={"receipt_id": str(receipt_id)})

    def marks(self, **chapter) -> list[dict]:
        response = self.client.get(f"{BASE}/marks", params=CHAPTER | chapter)
        assert response.status_code == 200, response.text
        return response.json()["marks"]


@pytest.fixture
def api(monkeypatch):
    marks_api = MarksApi(monkeypatch)
    yield marks_api
    marks_api.close()


def _assert_error(response, status_code: int, error_code: str) -> None:
    assert (response.status_code, response.json().get("error_code")) == (status_code, error_code)


def test_every_route_requires_a_signed_in_end_user(api):
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    assert len(routes) == 6
    assert all(route.endpoint.__auth_config__.require_auth and not route.endpoint.__auth_config__.optional_auth for route in routes)

    for actor in (None, uuid4()):
        api.actor = actor
        responses = [
            api.client.get(f"{BASE}/marks", params=CHAPTER),
            api.bookmark(),
            api.highlight("blue"),
            api.remove("bookmarks"),
            api.remove("highlights"),
            api.restore(uuid4()),
        ]
        assert [response.status_code for response in responses] == [401] * 6


def test_saved_marks_read_back_with_camel_case_identity_and_are_never_cached(api):
    saved = api.bookmark()
    api.wait(5)
    highlighted = api.highlight("purple")

    assert saved.status_code == highlighted.status_code == 200
    assert saved.json() == {
        "id": saved.json()["id"],
        "kind": "bookmark",
        "youversionBibleId": "1392",
        "passageId": "JHN.3.16",
        "bookCode": "JHN",
        "chapter": 3,
        "verse": 16,
        "color": None,
        "createdAt": "2026-12-15T02:00:00Z",
    }
    read = api.client.get(f"{BASE}/marks", params=CHAPTER)
    assert read.json() == {"youversionBibleId": "1392", "bookCode": "JHN", "chapter": 3, "marks": [saved.json(), highlighted.json()]}
    assert highlighted.json()["color"] == "purple"
    removed = api.remove("bookmarks")
    assert {response.headers["Cache-Control"] for response in (saved, highlighted, read, removed)} == {"no-store"}


def test_repeating_and_recoloring_keep_one_mark_and_its_added_time(api):
    first_bookmark, first_highlight = api.bookmark().json(), api.highlight("yellow").json()
    api.wait(3600)

    assert api.bookmark().json() == first_bookmark
    assert api.highlight("yellow").json() == first_highlight
    assert api.highlight("green").json() == first_highlight | {"color": "green"}
    assert len(api.marks()) == 2


def test_marks_belong_to_one_version(api):
    api.highlight("yellow")
    api.highlight("blue", youversion_bible_id="111")

    assert [mark["color"] for mark in api.marks()] == ["yellow"]
    assert [mark["color"] for mark in api.marks(youversion_bible_id="111")] == ["blue"]


@pytest.mark.parametrize(
    ("verse", "error_code"),
    [
        ({"youversion_bible_id": "999"}, "VERSION_NOT_FOUND"),
        ({"youversion_bible_id": StubBibleCatalog.RETIRED}, "VERSION_NOT_FOUND"),
        ({"passage_id": "JHN.3.99"}, "PASSAGE_NOT_FOUND"),
        ({"passage_id": "JHN.3.19"}, "PASSAGE_NOT_FOUND"),
        ({"passage_id": "JHN.3"}, "PASSAGE_NOT_FOUND"),
    ],
    ids=["unknown-version", "retired-version", "unknown-verse", "merged-into-18", "not-a-verse"],
)
def test_marks_need_a_verse_the_catalog_offers(api, verse, error_code):
    _assert_error(api.bookmark(**verse), 404, error_code)
    _assert_error(api.highlight("blue", **verse), 404, error_code)
    assert api.repository.rows == {}


def test_chapter_read_rejects_an_unknown_version_or_book(api):
    _assert_error(api.client.get(f"{BASE}/marks", params=CHAPTER | {"youversion_bible_id": "999"}), 404, "VERSION_NOT_FOUND")
    _assert_error(api.client.get(f"{BASE}/marks", params=CHAPTER | {"book_code": "XXX"}), 404, "PASSAGE_NOT_FOUND")


def test_requests_outside_the_contract_are_rejected(api):
    assert api.highlight("red").status_code == 422
    assert api.client.put(f"{BASE}/highlights", json=VERSE).status_code == 422
    assert api.bookmark(color="blue").status_code == 422
    # Neither a claimed owner nor a display snippet is part of a mark's identity.
    assert api.bookmark(user_id=str(ALICE_END_USER_ID)).status_code == 422
    assert api.bookmark(text="For God so loved the world").status_code == 422


@pytest.mark.parametrize(("removed", "kept"), [("bookmarks", "highlight"), ("highlights", "bookmark")])
def test_removing_one_kind_keeps_the_other(api, removed, kept):
    api.bookmark()
    api.highlight("green")

    receipt = api.remove(removed)

    assert receipt.status_code == 200
    assert receipt.json() == {"receiptId": receipt.json()["receiptId"], "undoWindowSeconds": 10}
    assert [mark["kind"] for mark in api.marks()] == [kept]
    _assert_error(api.remove(removed), 404, "MARK_NOT_FOUND")


def test_undo_restores_the_exact_mark_once(api):
    api.highlight("yellow")
    original = api.highlight("purple").json()
    api.wait(3600)
    receipt_id = api.remove("highlights").json()["receiptId"]
    api.wait(10)

    restored = api.restore(receipt_id)

    assert restored.status_code == 200
    assert restored.json() == original
    assert api.marks() == [original]
    _assert_error(api.restore(receipt_id), 409, "MARK_ALREADY_RESTORED")


def test_undo_is_accepted_until_the_network_allowance_ends(api):
    api.bookmark()
    receipt_id = api.remove("bookmarks").json()["receiptId"]
    api.wait(60.001)
    _assert_error(api.restore(receipt_id), 404, "MARK_RECEIPT_NOT_FOUND")
    assert api.marks() == []

    api.bookmark()
    receipt_id = api.remove("bookmarks").json()["receiptId"]
    api.wait(60)
    assert api.restore(receipt_id).status_code == 200


def test_adding_the_mark_again_is_new_and_voids_the_old_receipt(api):
    api.highlight("yellow")
    receipt_id = api.remove("highlights").json()["receiptId"]
    api.wait(5)

    again = api.highlight("blue").json()

    assert again["createdAt"] == "2026-12-15T02:00:05Z"
    _assert_error(api.restore(receipt_id), 404, "MARK_RECEIPT_NOT_FOUND")
    assert api.marks() == [again]


def test_another_account_cannot_read_change_or_restore_a_mark(api):
    original = api.highlight("yellow").json()

    api.actor = BOB_AUTH_ID
    assert api.marks() == []
    _assert_error(api.remove("highlights"), 404, "MARK_NOT_FOUND")
    api.highlight("blue")
    api.actor = ALICE_AUTH_ID
    assert api.marks() == [original]

    receipt_id = api.remove("highlights").json()["receiptId"]
    api.actor = BOB_AUTH_ID
    _assert_error(api.restore(receipt_id), 404, "MARK_RECEIPT_NOT_FOUND")
    api.actor = ALICE_AUTH_ID
    assert api.restore(receipt_id).json() == original


def test_a_mark_in_a_retired_version_can_still_be_removed_and_restored(api):
    api.repository.seed_retired(user_id=ALICE_END_USER_ID, kind=VerseMarkKind.BOOKMARK, now=START)

    receipt = api.remove("bookmarks", youversion_bible_id=StubBibleCatalog.RETIRED)

    assert receipt.status_code == 200
    assert api.restore(receipt.json()["receiptId"]).json()["youversionBibleId"] == StubBibleCatalog.RETIRED
