"""Protection of past and near-term Daily lessons through the mounted Admin API, on real PostgreSQL (ROO-455)."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import pytest
from httpx import Response

from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture
from tests.routers.admin.v1.content.test_admin_devotion_questions import LOCALES, SCHEDULE, Editor, editor, prompts, wording  # noqa: F401 - pytest fixture
from tests.routers.apis.v1.test_app_support import ADMIN

TODAY = date(2197, 5, 1)
YESTERDAY = date(2197, 4, 30)
DAY_SIX = date(2197, 5, 7)
DAY_SEVEN = date(2197, 5, 8)


@pytest.fixture
def desk(editor: Editor) -> Editor:  # noqa: F811 - pytest fixture
    editor.now = datetime(2197, 5, 1, 12, tzinfo=timezone.utc)
    return editor


async def assign(desk: Editor, method: str, lesson_date: date, devotion_id: str | None = None) -> Response:
    body = {"devotion_id": devotion_id} if devotion_id else None
    return await desk.client.request(method, f"{SCHEDULE}/{lesson_date}", json=body, headers=ADMIN)


async def use(desk: Editor, devotion_id: str, *lesson_dates: date) -> None:
    """Assign the dates as they stand today, including dates that were assigned before they passed."""
    for lesson_date in lesson_dates:
        await desk.session.fetchval(
            "INSERT INTO devotion.daily_lesson_schedule (date, devotion_id) VALUES ($1, $2) RETURNING id", lesson_date, UUID(devotion_id)
        )


async def assigned(desk: Editor, lesson_date: date) -> str | None:
    response = await desk.client.get(SCHEDULE, params={"from": str(lesson_date), "to": str(lesson_date)}, headers=ADMIN)
    return response.json()["items"][0]["devotionId"]


def outcome(response: Response) -> tuple[int, str | None]:
    return response.status_code, response.json().get("error_code") if response.content else None


def content_changes(devotion: dict) -> list[tuple[str, str, dict | None]]:
    """Every request that changes the Scripture, wording, membership, or order of the Devotion."""
    first, second = (question["id"] for question in devotion["questions"])
    return [
        ("PUT", "", {"passage_start": "JHN.3.16", "passage_end": "JHN.3.17"}),
        ("PUT", f"/questions/{first}", prompts("Reworded")),
        ("PUT", "/questions/wording", wording((first, "Reworded", LOCALES), (second, "Reworded too", LOCALES))),
        ("PUT", "/translations/en", {"reflect": ["Reworded", "How will you respond? (en)"], "apply": "Apply", "pray": "Pray"}),
        ("PUT", "/questions/order", {"question_ids": [second, first]}),
        ("POST", "/questions", prompts("Third")),
        ("DELETE", f"/questions/{second}", None),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("used_on", [(date(2190, 1, 1),), (YESTERDAY,), (TODAY,), (DAY_SIX,), (DAY_SIX, date(2197, 9, 1))], ids=str)
async def test_scripture_and_questions_of_a_protected_devotion_cannot_change(desk: Editor, used_on: tuple[date, ...]) -> None:
    devotion = await desk.publish()
    await use(desk, devotion["id"], *used_on)

    for method, path, body in content_changes(devotion):
        rejected = await desk.call(method, f"/{devotion['id']}{path}", body)
        assert outcome(rejected) == (409, "DEVOTION_PROTECTED"), (method, path)
        assert rejected.json()["context"] == {"devotion_id": devotion["id"], "protected_through": "2197-05-07"}

    assert await desk.ok("GET", f"/{devotion['id']}") == devotion


@pytest.mark.asyncio
async def test_a_devotion_first_used_on_day_seven_can_still_change(desk: Editor) -> None:
    devotion = await desk.publish()
    await use(desk, devotion["id"], DAY_SEVEN)

    for method, path, body in content_changes(devotion):
        assert (await desk.call(method, f"/{devotion['id']}{path}", body)).status_code in {200, 201, 204}, (method, path)

    desk.now += timedelta(days=1)
    rejected = await desk.call("PUT", f"/{devotion['id']}", {"passage_start": "JHN.1.1", "passage_end": "JHN.1.1"})
    assert outcome(rejected) == (409, "DEVOTION_PROTECTED")


@pytest.mark.asyncio
async def test_apply_and_pray_of_a_protected_devotion_stay_editable(desk: Editor) -> None:
    devotion = await desk.publish()
    await use(desk, devotion["id"], YESTERDAY, TODAY)

    saved = await desk.ok("PUT", f"/{devotion['id']}/translations/en", {"apply": "Call a friend", "pray": "Lord, lead me"})
    assert (saved["apply"], saved["pray"]) == ("Call a friend", "Lord, lead me")
    legacy = await desk.ok("PUT", f"/{devotion['id']}/translations/en", {"reflect": saved["reflect"], "apply": "Call a neighbour", "pray": "Amen"})
    assert (legacy["apply"], legacy["pray"]) == ("Call a neighbour", "Amen")

    assert (await desk.ok("GET", f"/{devotion['id']}"))["questions"] == devotion["questions"]


@pytest.mark.asyncio
async def test_saving_a_protected_devotion_without_changes_is_accepted(desk: Editor) -> None:
    devotion = await desk.publish()
    first, second = (question["id"] for question in devotion["questions"])
    await use(desk, devotion["id"], TODAY)

    await desk.ok("PUT", f"/{devotion['id']}", {"passage_start": "JHN.3.16", "passage_end": "JHN.3.18"})
    await desk.ok("PUT", f"/{devotion['id']}/questions/{first}", prompts("Who is God?", tuple(reversed(LOCALES))))
    await desk.ok("PUT", f"/{devotion['id']}/questions/wording", wording((second, "How will you respond?", LOCALES), (first, "Who is God?", LOCALES)))
    await desk.ok("PUT", f"/{devotion['id']}/questions/order", {"question_ids": [first, second]})

    assert await desk.ok("GET", f"/{devotion['id']}") == devotion


@pytest.mark.asyncio
async def test_a_legacy_save_cannot_wipe_or_shift_the_wording_of_a_partly_translated_language(desk: Editor) -> None:
    await desk.session.execute("UPDATE public.system_locale SET is_active = false WHERE language_code = 'zh' AND script_code = 'Hans'")
    devotion_id, first = await _devotion_with_only_question_two_in(desk, "zh-Hans-CN")
    await use(desk, devotion_id, TODAY)
    before = (await desk.ok("GET", f"/{devotion_id}"))["questions"]

    # Without Apply and Pray in this language the client has never been shown its prompts.
    await desk.ok("PUT", f"/{devotion_id}/translations/zh-Hans-CN", {"reflect": [], "apply": "Apply", "pray": "Pray"})
    assert (await desk.ok("GET", f"/{devotion_id}"))["questions"] == before
    # The list does not say that its only prompt belongs to the second question.
    await desk.ok("PUT", f"/{devotion_id}/translations/zh-Hans-CN", {"reflect": ["Second (zh-Hans-CN)"], "apply": "Apply", "pray": "Pray"})
    assert (await desk.ok("GET", f"/{devotion_id}"))["questions"] == before
    assert before[0]["id"] == first and len(before[0]["translations"]) == 2


async def _devotion_with_only_question_two_in(desk: Editor, partial_locale: str) -> tuple[str, str]:
    active = tuple(code for code in LOCALES if code != partial_locale)
    devotion = await desk.create()
    first, second = (question["id"] for question in devotion["questions"])
    await desk.ok("PUT", f"/{devotion['id']}/questions/{first}", prompts("First", active))
    await desk.ok("PUT", f"/{devotion['id']}/questions/{second}", prompts("Second"))
    await desk.translate(devotion["id"], active)
    await desk.ok("POST", f"/{devotion['id']}/publish")
    return devotion["id"], first


@pytest.mark.asyncio
async def test_a_duplicate_of_a_protected_devotion_can_be_revised(desk: Editor) -> None:
    source = await desk.publish()
    await use(desk, source["id"], TODAY)
    copy = await desk.ok("POST", f"/{source['id']}/duplicate")

    for method, path, body in content_changes(copy):
        assert (await desk.call(method, f"/{copy['id']}{path}", body)).status_code in {200, 201, 204}, (method, path)

    assert await desk.ok("GET", f"/{source['id']}") == source


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("lesson_date", "error_code"), [(YESTERDAY, "DAILY_LESSON_DATE_IN_PAST"), (TODAY, "DAILY_LESSON_DATE_PROTECTED"), (DAY_SIX, "DAILY_LESSON_DATE_PROTECTED")]
)
async def test_a_protected_assignment_cannot_be_replaced_or_removed(desk: Editor, lesson_date: date, error_code: str) -> None:
    current, other = (await desk.publish())["id"], (await desk.publish())["id"]
    await use(desk, current, lesson_date)

    assert outcome(await assign(desk, "PUT", lesson_date, other)) == (409, error_code)
    assert outcome(await assign(desk, "DELETE", lesson_date)) == (409, error_code)
    assert (await assign(desk, "POST", lesson_date, other)).status_code == 409

    assert await assigned(desk, lesson_date) == current


@pytest.mark.asyncio
async def test_an_assignment_on_day_seven_can_be_replaced_and_removed(desk: Editor) -> None:
    current, other = (await desk.publish())["id"], (await desk.publish())["id"]
    assert (await assign(desk, "POST", DAY_SEVEN, current)).status_code == 201

    assert (await assign(desk, "PUT", DAY_SEVEN, other)).status_code == 200
    assert await assigned(desk, DAY_SEVEN) == other
    assert (await assign(desk, "DELETE", DAY_SEVEN)).status_code == 204
    assert await assigned(desk, DAY_SEVEN) is None


@pytest.mark.asyncio
async def test_only_empty_dates_from_today_on_can_be_filled(desk: Editor) -> None:
    devotion, other = (await desk.publish())["id"], (await desk.publish())["id"]

    assert outcome(await assign(desk, "POST", YESTERDAY, devotion)) == (409, "DAILY_LESSON_DATE_IN_PAST")
    for lesson_date in (TODAY, DAY_SIX, DAY_SEVEN):
        assert (await assign(desk, "POST", lesson_date, devotion)).status_code == 201
        assert outcome(await assign(desk, "POST", lesson_date, other)) == (409, "DAILY_LESSON_DATE_ALREADY_SCHEDULED")
        assert await assigned(desk, lesson_date) == devotion


@pytest.mark.asyncio
async def test_replacing_or_removing_an_empty_date_in_the_window_reports_that_nothing_is_scheduled(desk: Editor) -> None:
    devotion = (await desk.publish())["id"]

    assert outcome(await assign(desk, "PUT", TODAY, devotion)) == (404, "DAILY_LESSON_SCHEDULE_NOT_FOUND")
    assert outcome(await assign(desk, "DELETE", TODAY)) == (404, "DAILY_LESSON_SCHEDULE_NOT_FOUND")


@pytest.mark.asyncio
async def test_dates_are_counted_in_utc(desk: Editor) -> None:
    current, other = (await desk.publish())["id"], (await desk.publish())["id"]
    await use(desk, current, DAY_SEVEN)

    # Still May 1 in Toronto, already May 2 in UTC, so May 8 is day six.
    desk.now = datetime(2197, 5, 1, 23, 30, tzinfo=timezone(timedelta(hours=-4)))
    assert outcome(await assign(desk, "PUT", DAY_SEVEN, other)) == (409, "DAILY_LESSON_DATE_PROTECTED")
    assert outcome(await assign(desk, "POST", TODAY, other)) == (409, "DAILY_LESSON_DATE_IN_PAST")
