"""HTTP seam for Prayer requests, prayer acknowledgements, and comments/Encouragements (ROO-133).

Reuses the publication world, so a transfer, archive, or departure made through one route is what the
next prayer or comment call sees.
"""

from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from portal.domain.app.entities import EndUser
from portal.domain.fellowship.constants import FellowshipErrorCode
from portal.exceptions.responses import ApiBaseException
from portal.routers.apis.v1.fellowship_publications import add_comment, list_comments, pray, update_prayer_outcome, withdraw_comment
from portal.serializers.apis.v1.fellowship_publications import AddCommentRequest, UpdatePrayerOutcomeRequest
from tests.routers.apis.v1.test_fellowship_groups import expect_error
from tests.routers.apis.v1.test_fellowship_publications import EVERYONE, setup
from tests.routers.apis.v1.test_fellowship_publications import World as PublicationWorld


class World(PublicationWorld):
    async def pray(self, actor: EndUser, publication_id: str) -> dict:
        self.act_as(actor)
        response = await pray(fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), publication_service=self.publication_service)
        return response.model_dump(mode="json", by_alias=True)

    async def outcome(self, actor: EndUser, publication_id: str, outcome: str, note: str | None = None) -> dict:
        self.act_as(actor)
        response = await update_prayer_outcome(
            fellowship_id=self.fellowship_id,
            publication_id=UUID(publication_id),
            request=UpdatePrayerOutcomeRequest(outcome=outcome, answer_note=note),
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def comment(self, actor: EndUser, publication_id: str, body: str = "Praying with you") -> dict:
        self.act_as(actor)
        response = await add_comment(
            fellowship_id=self.fellowship_id,
            publication_id=UUID(publication_id),
            request=AddCommentRequest(body=body),
            publication_service=self.publication_service,
        )
        return response.model_dump(mode="json", by_alias=True)

    async def comments(self, actor: EndUser, publication_id: str, *, page: int = 0, page_size: int = 50) -> dict:
        self.act_as(actor)
        response = await list_comments(
            fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), page=page, page_size=page_size, publication_service=self.publication_service
        )
        return response.model_dump(mode="json", by_alias=True)

    async def withdraw_comment(self, actor: EndUser, publication_id: str, comment_id: str) -> None:
        self.act_as(actor)
        await withdraw_comment(
            fellowship_id=self.fellowship_id, publication_id=UUID(publication_id), comment_id=UUID(comment_id), publication_service=self.publication_service
        )

    async def thread_readers(self, publication_id: str, people: dict[str, EndUser]) -> set[str]:
        found = set()
        for name, person in people.items():
            try:
                await self.comments(person, publication_id)
                found.add(name)
            except Exception:  # noqa: BLE001 - any refusal means the thread is not readable
                pass
        return found


async def prayer_world(monkeypatch):
    return await setup(monkeypatch, World)


# --- Prayer requests ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_publishes_a_prayer_request_with_its_outcome_and_count(monkeypatch) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)

    payload = await world.publish(people["member_a"], kind="prayer", title="Surgery", body="Please pray for my mother", groups=[group_a])

    assert payload["kind"] == "prayer" and payload["status"] == "active"
    assert payload["prayer"] == {"outcome": "ongoing", "answeredAt": None, "answerNote": None, "prayerCount": 0}
    assert payload["commentCount"] == 0
    assert payload["viewer"] == {
        "canEdit": True,
        "canWithdraw": True,
        "canHide": False,
        "canReport": False,
        "canPin": False,
        "canComment": True,
        "canPray": True,
        "hasPrayed": False,
        "canUpdatePrayerOutcome": True,
        "canRsvp": False,
    }
    assert await world.readers(payload["id"], people) == {"owner", "admin", "leader_a", "member_a"}
    assert [item["id"] for item in (await world.feed(people["leader_a"], kind="prayer"))["items"]] == [payload["id"]]


@pytest.mark.asyncio
async def test_prayer_requests_follow_the_same_audience_rules_as_posts(monkeypatch) -> None:
    world, people, group_a, group_b = await prayer_world(monkeypatch)

    await world.publish(people["unassigned"], kind="prayer")
    await world.publish(people["admin"], kind="prayer", groups=[group_a, group_b])
    await expect_error(world.publish(people["member_a"], kind="prayer", groups=[group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["member_a"], kind="prayer", groups=[group_a, group_b]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.publish(people["member_a"], kind="prayer", lesson_date="2026-11-28"), 400, FellowshipErrorCode.LESSON_DATE_NOT_ALLOWED)
    assert (await world.options(people["member_a"], "prayer"))["fellowshipWide"] is True


@pytest.mark.asyncio
async def test_a_public_audience_is_refused_for_prayer_requests(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)

    await expect_error(world.publish(world.owner, kind="prayer", scope="public"), 400, FellowshipErrorCode.INVALID_AUDIENCE)


@pytest.mark.asyncio
async def test_answering_is_not_withdrawal_and_only_the_author_sets_it(monkeypatch) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])

    await expect_error(world.outcome(people["leader_a"], request["id"], "answered"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.outcome(world.owner, request["id"], "answered"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    answered = await world.outcome(people["member_a"], request["id"], "answered", "  She is home  ")

    assert answered["status"] == "active"
    assert answered["prayer"]["outcome"] == "answered" and answered["prayer"]["answerNote"] == "She is home"
    answered_at = answered["prayer"]["answeredAt"]
    assert answered_at is not None
    assert await world.readers(request["id"], people) == {"owner", "admin", "leader_a", "member_a"}

    renoted = await world.outcome(people["member_a"], request["id"], "answered", "Home and well")
    assert (renoted["prayer"]["answeredAt"], renoted["prayer"]["answerNote"]) == (answered_at, "Home and well")
    reopened = await world.outcome(people["member_a"], request["id"], "ongoing")
    assert reopened["prayer"] == {"outcome": "ongoing", "answeredAt": None, "answerNote": None, "prayerCount": 0}

    await world.withdraw(people["member_a"], request["id"])
    await expect_error(world.read(people["leader_a"], request["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.outcome(people["member_a"], request["id"], "answered"), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_outcome_requests_are_validated(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer")
    post = await world.publish(people["member_a"])

    await expect_error(world.outcome(people["member_a"], request["id"], "withdrawn"), 400, FellowshipErrorCode.INVALID_PRAYER_OUTCOME)
    await expect_error(world.outcome(people["member_a"], request["id"], "ongoing", "note"), 400, FellowshipErrorCode.INVALID_PRAYER_OUTCOME)
    await expect_error(world.outcome(people["member_a"], post["id"], "answered"), 400, FellowshipErrorCode.NOT_A_PRAYER_REQUEST)
    with pytest.raises(ValidationError):
        UpdatePrayerOutcomeRequest(outcome="answered", answer_note="x" * 1001)
    with pytest.raises(ValidationError):
        UpdatePrayerOutcomeRequest.model_validate({"outcome": "answered", "status": "withdrawn"})


# --- Praying ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_repeated_prayer_counts_each_person_once(monkeypatch) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])

    first = await world.pray(people["leader_a"], request["id"])
    again = await world.pray(people["leader_a"], request["id"])
    await world.pray(world.owner, request["id"])

    assert first["prayer"]["prayerCount"] == 1
    assert again["prayer"]["prayerCount"] == 1
    assert (again["viewer"]["hasPrayed"], again["viewer"]["canPray"]) == (True, False)
    assert (await world.read(people["member_a"], request["id"]))["prayer"]["prayerCount"] == 2
    listed = (await world.feed(people["leader_a"], kind="prayer"))["items"][0]
    assert (listed["prayer"]["prayerCount"], listed["viewer"]["hasPrayed"]) == (2, True)
    assert (await world.feed(people["member_a"], kind="prayer"))["items"][0]["viewer"]["hasPrayed"] is False
    assert len(world.publications.prayers) == 2


@pytest.mark.asyncio
async def test_only_audience_readers_pray_and_only_for_ongoing_prayer_requests(monkeypatch) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])
    post = await world.publish(people["member_a"], groups=[group_a])

    await expect_error(world.pray(people["member_b"], request["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.pray(people["leader_a"], post["id"]), 400, FellowshipErrorCode.NOT_A_PRAYER_REQUEST)
    await world.pray(people["leader_a"], request["id"])
    await world.outcome(people["member_a"], request["id"], "answered")

    await expect_error(world.pray(world.owner, request["id"]), 409, FellowshipErrorCode.PRAYER_ANSWERED)
    retried = await world.pray(people["leader_a"], request["id"])
    assert retried["prayer"]["prayerCount"] == 1 and retried["viewer"]["hasPrayed"] is True


@pytest.mark.asyncio
async def test_hidden_prayer_requests_take_no_new_prayer_or_comments(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer")
    await world.hide(world.owner, request["id"])

    await expect_error(world.pray(people["admin"], request["id"]), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)
    await expect_error(world.comment(people["admin"], request["id"]), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)
    await expect_error(world.outcome(people["member_a"], request["id"], "answered"), 409, FellowshipErrorCode.PUBLICATION_HIDDEN)
    await expect_error(world.comments(people["member_a"], request["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    assert (await world.comments(world.owner, request["id"]))["total"] == 0


# --- Comments and Encouragements ----------------------------------------------------------


@pytest.mark.asyncio
async def test_comments_have_a_camel_case_contract_and_list_oldest_first(monkeypatch) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])

    first = await world.comment(people["leader_a"], request["id"], "  Praying for you  ")
    second = await world.comment(world.owner, request["id"], "Amen")
    page = await world.comments(people["member_a"], request["id"], page_size=1)

    assert first == {
        "id": first["id"],
        "publicationId": request["id"],
        "body": "Praying for you",
        "author": {"userId": str(people["leader_a"].id), "displayName": "Lia"},
        "createdAt": first["createdAt"],
        "viewer": {"canWithdraw": True},
    }
    assert (page["total"], page["totalPages"], page["pageSize"]) == (2, 2, 1)
    assert [item["id"] for item in page["items"]] == [first["id"]]
    assert page["items"][0]["viewer"] == {"canWithdraw": False}
    assert [item["id"] for item in (await world.comments(people["member_a"], request["id"], page=1, page_size=1))["items"]] == [second["id"]]
    assert (await world.read(people["member_a"], request["id"]))["commentCount"] == 2
    with pytest.raises(ValidationError):
        AddCommentRequest(body="")
    with pytest.raises(ValidationError):
        AddCommentRequest(body="x" * 1001)
    with pytest.raises(ApiBaseException) as blank:
        await world.comment(people["leader_a"], request["id"], "   ")
    assert blank.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["post", "share", "announcement"])
async def test_every_publication_kind_takes_comments_from_its_audience_only(monkeypatch, kind) -> None:
    world, people, group_a, _ = await prayer_world(monkeypatch)
    item = await world.publish(world.owner, kind=kind, groups=[group_a])

    await world.comment(people["member_a"], item["id"])

    assert await world.thread_readers(item["id"], people) == {"owner", "admin", "leader_a", "member_a"}
    await expect_error(world.comment(people["member_b"], item["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.comment(people["unassigned"], item["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_fellowship_wide_threads_are_open_to_the_whole_fellowship(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    item = await world.publish(people["member_b"], kind="prayer")

    for person in people.values():
        await world.comment(person, item["id"])

    assert await world.thread_readers(item["id"], people) == EVERYONE
    assert (await world.read(people["unassigned"], item["id"]))["commentCount"] == len(EVERYONE)


@pytest.mark.asyncio
async def test_only_the_comment_author_withdraws_and_repeating_is_harmless(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    item = await world.publish(people["member_a"])
    comment = await world.comment(people["member_b"], item["id"])

    await expect_error(world.withdraw_comment(people["member_a"], item["id"], comment["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.withdraw_comment(world.owner, item["id"], comment["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await world.withdraw_comment(people["member_b"], item["id"], comment["id"])
    await world.withdraw_comment(people["member_b"], item["id"], comment["id"])

    assert (await world.comments(world.owner, item["id"]))["items"] == []
    assert (await world.read(world.owner, item["id"]))["commentCount"] == 0
    await expect_error(world.withdraw_comment(people["member_a"], item["id"], comment["id"]), 404, FellowshipErrorCode.COMMENT_NOT_FOUND)
    await expect_error(world.withdraw_comment(people["member_b"], item["id"], str(uuid4())), 404, FellowshipErrorCode.COMMENT_NOT_FOUND)
    other = await world.publish(people["member_a"])
    await expect_error(world.withdraw_comment(people["member_b"], other["id"], comment["id"]), 404, FellowshipErrorCode.COMMENT_NOT_FOUND)


# --- Transfer, archive, departure ---------------------------------------------------------


@pytest.mark.asyncio
async def test_the_own_content_path_after_transfer_keeps_the_old_groups_thread_closed(monkeypatch) -> None:
    world, people, group_a, group_b = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])
    await world.comment(people["leader_a"], request["id"], "Private to Group A")
    await world.pray(people["leader_a"], request["id"])

    await world.move(world.owner, people["member_a"], group_b)

    as_author = await world.read(people["member_a"], request["id"])
    assert as_author["commentCount"] is None
    assert (as_author["prayer"]["outcome"], as_author["prayer"]["prayerCount"]) == ("ongoing", None)
    assert {key: as_author["viewer"][key] for key in ("canComment", "canPray", "canUpdatePrayerOutcome", "canWithdraw")} == {
        "canComment": False,
        "canPray": False,
        "canUpdatePrayerOutcome": False,
        "canWithdraw": True,
    }
    await expect_error(world.comments(people["member_a"], request["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.comment(people["member_a"], request["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.pray(people["member_a"], request["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.outcome(people["member_a"], request["id"], "answered"), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await world.withdraw(people["member_a"], request["id"])
    await expect_error(world.comments(people["leader_a"], request["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)


@pytest.mark.asyncio
async def test_transferred_commenters_lose_the_thread_but_may_still_withdraw_their_comment(monkeypatch) -> None:
    world, people, group_a, group_b = await prayer_world(monkeypatch)
    item = await world.publish(people["leader_a"], groups=[group_a])
    comment = await world.comment(people["member_a"], item["id"])
    other = await world.comment(people["leader_a"], item["id"])

    await world.move(world.owner, people["member_a"], group_b)

    await expect_error(world.comments(people["member_a"], item["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.withdraw_comment(people["member_a"], item["id"], other["id"]), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await world.withdraw_comment(people["member_a"], item["id"], comment["id"])
    assert [entry["id"] for entry in (await world.comments(people["leader_a"], item["id"]))["items"]] == [other["id"]]


@pytest.mark.asyncio
async def test_archived_groups_refuse_new_comments_prayer_and_outcomes_but_keep_history(monkeypatch) -> None:
    world, people, group_a, group_b = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer", groups=[group_a])
    shared = await world.publish(world.owner, kind="prayer", groups=[group_a, group_b])
    comment = await world.comment(people["member_a"], request["id"])
    await world.pray(people["leader_a"], request["id"])

    await world.archive_group(world.owner, group_a)

    history = await world.comments(world.owner, request["id"])
    assert [item["id"] for item in history["items"]] == [comment["id"]]
    as_manager = await world.read(world.owner, request["id"])
    assert (as_manager["viewer"]["canComment"], as_manager["viewer"]["canPray"], as_manager["prayer"]["prayerCount"]) == (False, False, 1)
    await expect_error(world.comment(world.owner, request["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.pray(world.owner, request["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.comment(people["member_b"], shared["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await expect_error(world.pray(people["member_b"], shared["id"]), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    assert (await world.comments(people["member_b"], shared["id"]))["total"] == 0
    await expect_error(world.comments(people["member_a"], request["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    await expect_error(world.outcome(people["member_a"], request["id"], "answered"), 409, FellowshipErrorCode.GROUP_ARCHIVED)
    await world.withdraw_comment(people["member_a"], request["id"], comment["id"])
    assert (await world.comments(world.owner, request["id"]))["total"] == 0


@pytest.mark.asyncio
async def test_leaving_ends_every_prayer_and_comment_path(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    request = await world.publish(people["member_a"], kind="prayer")
    comment = await world.comment(people["member_b"], request["id"])
    await world.pray(people["member_b"], request["id"])

    await world.leave(people["member_b"])

    await expect_error(world.comments(people["member_b"], request["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.comment(people["member_b"], request["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.pray(people["member_b"], request["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    await expect_error(world.withdraw_comment(people["member_b"], request["id"], comment["id"]), 403, FellowshipErrorCode.NOT_MEMBER)
    assert (await world.read(people["member_a"], request["id"]))["prayer"]["prayerCount"] == 1

    token = await world.invite(world.owner)
    await world.join(people["member_b"], token)
    await expect_error(world.withdraw_comment(people["member_b"], request["id"], comment["id"]), 403, FellowshipErrorCode.PERMISSION_DENIED)
    rejoined = await world.pray(people["member_b"], request["id"])
    assert (rejoined["prayer"]["prayerCount"], rejoined["viewer"]["hasPrayed"]) == (1, True)


@pytest.mark.asyncio
async def test_unknown_publications_answer_not_found(monkeypatch) -> None:
    world, people, _, _ = await prayer_world(monkeypatch)
    missing = str(uuid4())

    await expect_error(world.pray(world.owner, missing), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.comment(world.owner, missing), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.comments(world.owner, missing), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.outcome(world.owner, missing, "answered"), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
    await expect_error(world.withdraw_comment(people["admin"], missing, str(uuid4())), 404, FellowshipErrorCode.PUBLICATION_NOT_FOUND)
