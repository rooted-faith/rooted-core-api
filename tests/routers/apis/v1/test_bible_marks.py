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
    assert len(routes) == 9
    assert all(route.endpoint.__auth_config__.require_auth and not route.endpoint.__auth_config__.optional_auth for route in routes)

    for actor in (None, uuid4()):
        api.actor = actor
        responses = [
            api.client.get(f"{BASE}/marks", params=CHAPTER),
            api.client.get(f"{BASE}/bookmarks"),
            api.client.get(f"{BASE}/highlights"),
            api.client.get(f"{BASE}/marks/summary"),
            api.bookmark(),
            api.highlight("blue"),
            api.remove("bookmarks"),
            api.remove("highlights"),
            api.restore(uuid4()),
        ]
        assert [response.status_code for response in responses] == [401] * 9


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


def test_bookmark_collection_defaults_to_newest_added_and_keeps_each_versions_text(api):
    api.bookmark()
    api.wait(1)
    newer = api.bookmark(youversion_bible_id="111").json()

    page = api.client.get(f"{BASE}/bookmarks")

    assert page.status_code == 200
    assert page.headers["Cache-Control"] == "no-store"
    body = page.json()
    assert (body["page"], body["pageSize"], body["total"], body["totalPages"]) == (0, 20, 2, 1)
    assert [item["version"]["youversionBibleId"] for item in body["items"]] == ["111", "1392"]
    assert [item["preview"] for item in body["items"]] == ["111 John 3:16", "1392 John 3:16"]
    assert body["items"][0] == {
        "id": newer["id"],
        "kind": "bookmark",
        "version": {
            "youversionBibleId": "111",
            "abbreviation": "WEB",
            "localizedAbbreviation": "WEB",
            "title": "World English Bible",
            "localizedTitle": "World English Bible",
            "languageTag": "en",
            "isActive": True,
        },
        "passageId": "JHN.3.16",
        "bookCode": "JHN",
        "bookTitle": "John",
        "chapter": 3,
        "verse": 16,
        "preview": "111 John 3:16",
        "color": None,
        "createdAt": "2026-12-15T02:00:01Z",
    }


def test_highlight_collection_keeps_color_and_recoloring_does_not_reorder_it(api):
    first = api.highlight("yellow").json()
    api.wait(1)
    api.highlight("blue", passage_id="JHN.3.17")
    api.wait(5)

    recolored = api.highlight("purple").json()
    page = api.client.get(f"{BASE}/highlights")

    assert recolored["createdAt"] == first["createdAt"]
    assert [(item["passageId"], item["color"], item["createdAt"]) for item in page.json()["items"]] == [
        ("JHN.3.17", "blue", "2026-12-15T02:00:01Z"),
        ("JHN.3.16", "purple", "2026-12-15T02:00:00Z"),
    ]
    assert api.client.get(f"{BASE}/bookmarks").json()["total"] == 0


def test_scripture_order_keeps_two_versions_of_one_reference_together(api):
    api.bookmark()
    api.bookmark(youversion_bible_id="111")
    api.bookmark(passage_id="ACT.1.1")
    api.bookmark(passage_id="GEN.1.1")
    api.bookmark(passage_id="JHN.3.17")

    page = api.client.get(f"{BASE}/bookmarks", params={"sort": "scripture"})

    assert [(item["version"]["youversionBibleId"], item["passageId"]) for item in page.json()["items"]] == [
        ("1392", "GEN.1.1"),
        ("111", "JHN.3.16"),
        ("1392", "JHN.3.16"),
        ("1392", "JHN.3.17"),
        ("1392", "ACT.1.1"),
    ]
    assert api.client.get(f"{BASE}/bookmarks", params={"sort": "color"}).status_code == 422


def test_scripture_order_follows_the_canon_when_catalog_sequences_would_interleave(api):
    api.bookmark(youversion_bible_id="111", passage_id="MAT.1.1")
    api.bookmark(passage_id="PSA.1.1")
    api.bookmark(youversion_bible_id="111", passage_id="ACT.1.1")

    page = api.client.get(f"{BASE}/bookmarks", params={"sort": "scripture"})

    assert [item["passageId"] for item in page.json()["items"]] == ["PSA.1.1", "MAT.1.1", "ACT.1.1"]


def test_collection_pages_cover_every_mark_once(api):
    api.bookmark(passage_id="GEN.1.1")
    api.wait(1)
    api.bookmark()
    api.wait(1)
    api.bookmark(youversion_bible_id="111")

    first = api.client.get(f"{BASE}/bookmarks", params={"page_size": 2}).json()
    second = api.client.get(f"{BASE}/bookmarks", params={"page_size": 2, "page": 1}).json()
    beyond = api.client.get(f"{BASE}/bookmarks", params={"page_size": 2, "page": 2}).json()
    ids = [item["id"] for item in first["items"] + second["items"]]

    assert (first["total"], first["totalPages"], len(first["items"]), len(second["items"])) == (3, 2, 2, 1)
    assert len(ids) == len(set(ids)) == 3
    assert beyond == {"items": [], "page": 2, "pageSize": 2, "total": 3, "totalPages": 2}


def test_version_filter_counts_its_scope_and_an_unknown_version_is_not_empty(api):
    api.bookmark()
    api.highlight("blue", youversion_bible_id="111")
    api.highlight("green")

    filtered = api.client.get(f"{BASE}/highlights", params={"youversion_bible_id": "1392"})
    summary = api.client.get(f"{BASE}/marks/summary")
    missing = api.client.get(f"{BASE}/bookmarks", params={"youversion_bible_id": "999"})

    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["color"] == "green"
    assert summary.json()["bookmarkCount"] == 1
    assert summary.json()["highlightCount"] == 2
    _assert_error(missing, 404, "VERSION_NOT_FOUND")


def test_an_empty_collection_is_a_successful_empty_page(api):
    page = api.client.get(f"{BASE}/bookmarks")
    summary = api.client.get(f"{BASE}/marks/summary")

    assert page.status_code == summary.status_code == 200
    assert page.json()["items"] == []
    assert page.json()["total"] == 0
    assert summary.json() == {"bookmarkCount": 0, "highlightCount": 0, "latest": None}


def test_latest_verse_follows_original_added_time_across_both_kinds(api):
    api.bookmark()
    api.wait(1)
    api.bookmark(passage_id="JHN.3.17")
    api.wait(1)
    api.highlight("purple")

    latest = api.client.get(f"{BASE}/marks/summary").json()["latest"]

    assert latest["passageId"] == "JHN.3.16"
    assert latest["collectedAt"] == "2026-12-15T02:00:02Z"
    assert latest["preview"] == "1392 John 3:16"
    assert latest["version"]["youversionBibleId"] == "1392"

    api.wait(10)
    api.highlight("green")
    assert api.client.get(f"{BASE}/marks/summary").json()["latest"]["collectedAt"] == "2026-12-15T02:00:02Z"

    receipt_id = api.remove("highlights").json()["receiptId"]
    after_removal = api.client.get(f"{BASE}/marks/summary").json()["latest"]
    assert (after_removal["passageId"], after_removal["collectedAt"]) == ("JHN.3.17", "2026-12-15T02:00:01Z")

    api.wait(5)
    assert api.restore(receipt_id).status_code == 200
    restored = api.client.get(f"{BASE}/marks/summary").json()["latest"]
    assert (restored["passageId"], restored["collectedAt"]) == ("JHN.3.16", "2026-12-15T02:00:02Z")

    api.remove("bookmarks", passage_id="JHN.3.17")
    api.remove("highlights")
    api.remove("bookmarks")
    assert api.client.get(f"{BASE}/marks/summary").json()["latest"] is None


def test_collection_reads_stay_with_their_owner(api):
    api.bookmark()
    api.highlight("yellow", youversion_bible_id="111")

    api.actor = BOB_AUTH_ID

    assert api.client.get(f"{BASE}/bookmarks").json()["total"] == 0
    assert api.client.get(f"{BASE}/highlights").json()["total"] == 0
    assert api.client.get(f"{BASE}/marks/summary").json() == {"bookmarkCount": 0, "highlightCount": 0, "latest": None}


def test_a_retired_version_stays_in_the_collection(api):
    api.repository.seed_retired(user_id=ALICE_END_USER_ID, kind=VerseMarkKind.BOOKMARK, now=START)

    page = api.client.get(f"{BASE}/bookmarks").json()
    filtered = api.client.get(f"{BASE}/bookmarks", params={"youversion_bible_id": StubBibleCatalog.RETIRED})

    assert page["total"] == 1
    assert page["items"][0]["version"]["isActive"] is False
    assert page["items"][0]["preview"] == "113 John 3:16"
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
