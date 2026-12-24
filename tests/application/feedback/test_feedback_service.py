"""ROO-374: feedback submission rules with stub ports, so they run without a migrated database."""

from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from portal.application.feedback.commands import SubmitFeedbackCommand
from portal.application.feedback.feedback_service import FeedbackService
from portal.domain.app.entities import EndUser, UserPreferences
from portal.domain.content.constants import FilePurpose
from portal.domain.feedback.constants import FeedbackStatus
from portal.exceptions.responses import ApiBaseException, TooManyRequestsException, UnauthorizedException


class World:
    """Stands in for every port of the service and records what it is asked to do."""

    def __init__(self):
        self.end_user: EndUser | None = None
        self.preferences: UserPreferences | None = None
        self.quota_left = True
        self.quota_taken = []
        self.quota_refunded = []
        self.fail_on: str | None = None
        self.inserted = []
        self.stored = []
        self.service = FeedbackService(feedback_repository=self, end_user_repository=self, preferences_repository=self, feedback_files=self)

    async def get_by_auth_user_id(self, auth_user_id):
        return self.end_user if self.end_user and self.end_user.auth_user_id == auth_user_id else None

    async def get_by_user_id(self, user_id):
        return self.preferences

    async def take(self, user_id):
        self.quota_taken.append(user_id)
        return self.quota_left

    async def refund(self, user_id):
        self.quota_refunded.append(user_id)

    async def insert(self, feedback):
        if self.fail_on == "insert":
            raise RuntimeError("insert failed")
        self.inserted.append(feedback)

    async def store_feedback_files(self, feedback_id, commands):
        if self.fail_on == "store":
            raise RuntimeError("store failed")
        self.stored.append((feedback_id, commands))

    async def submit(self, auth_user_id=None, **changes):
        fields = dict(
            category="problem", content="Text", app_version="1.2.0", build_number="128", platform="ios", os_version="26.1", device_model="iPhone", locale="en"
        )
        return await self.service.submit(auth_user_id=auth_user_id, command=SubmitFeedbackCommand(**(fields | changes)), quota=self)


def image(kind: str, size: tuple[int, int] = (2, 2)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size).save(output, kind)
    return output.getvalue()


@pytest.mark.asyncio
async def test_guest_submission_has_no_identity():
    world = World()
    receipt = await world.submit()

    [feedback] = world.inserted
    assert (feedback.id, feedback.created_at) == (receipt.id, receipt.created_at)
    assert feedback.id.version == 7
    assert (feedback.user_id, feedback.user_name, feedback.email, feedback.status) == (None, None, None, FeedbackStatus.NEW)
    assert (world.quota_taken, world.quota_refunded) == ([None], [])
    assert world.stored == []


@pytest.mark.asyncio
async def test_signed_in_submission_snapshots_the_end_user_and_keeps_email_cleared():
    world = World()
    world.end_user = EndUser(id=uuid4(), auth_user_id=uuid4())
    world.preferences = UserPreferences(id=uuid4(), user_id=world.end_user.id, display_name="Reader")
    await world.submit(world.end_user.auth_user_id)

    [feedback] = world.inserted
    assert (feedback.user_id, feedback.user_name, feedback.email) == (world.end_user.id, "Reader", None)
    assert world.quota_taken == [world.end_user.id]


@pytest.mark.asyncio
async def test_a_credential_without_an_end_user_is_refused():
    world = World()
    with pytest.raises(UnauthorizedException):
        await world.submit(uuid4())
    assert (world.quota_taken, world.inserted) == ([], [])


@pytest.mark.asyncio
async def test_images_are_stored_in_order_with_the_type_of_their_bytes():
    world = World()
    contents = [image("WEBP"), image("PNG"), image("JPEG")]
    receipt = await world.submit(images=contents)

    [(feedback_id, uploads)] = world.stored
    assert feedback_id == receipt.id
    assert [upload.content for upload in uploads] == contents
    assert [(upload.filename, upload.content_type) for upload in uploads] == [
        ("feedback-1.webp", "image/webp"),
        ("feedback-2.png", "image/png"),
        ("feedback-3.jpg", "image/jpeg"),
    ]
    assert {upload.purpose for upload in uploads} == {FilePurpose.FEEDBACK}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("images", "error_code"),
    [
        ([image("PNG")] * 4, "FEEDBACK_TOO_MANY_IMAGES"),
        ([image("PNG") + b"\0" * 2 * 1024 * 1024], "FEEDBACK_IMAGE_TOO_LARGE"),
        ([b"not an image"], "FEEDBACK_IMAGE_INVALID"),
        ([image("PNG", (1, 2049))], "FEEDBACK_IMAGE_INVALID"),
    ],
)
async def test_invalid_images_store_nothing_and_do_not_use_the_quota(images, error_code):
    world = World()
    with pytest.raises(ApiBaseException) as raised:
        await world.submit(images=images)
    assert raised.value.error_code == error_code
    assert (world.quota_taken, world.inserted, world.stored) == ([], [], [])


@pytest.mark.asyncio
async def test_nothing_is_stored_when_the_daily_quota_is_used_up():
    world = World()
    world.quota_left = False
    with pytest.raises(TooManyRequestsException) as raised:
        await world.submit(images=[image("PNG")])
    assert raised.value.error_code == "FEEDBACK_DAILY_LIMIT_REACHED"
    assert (world.inserted, world.stored, world.quota_refunded) == ([], [], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_on", ["insert", "store"])
@pytest.mark.parametrize("signed_in", [True, False])
async def test_a_submission_that_fails_on_our_side_gives_the_quota_back(fail_on, signed_in):
    world = World()
    world.fail_on = fail_on
    if signed_in:
        world.end_user = EndUser(id=uuid4(), auth_user_id=uuid4())
    with pytest.raises(RuntimeError, match=f"{fail_on} failed"):
        await world.submit(world.end_user.auth_user_id if signed_in else None, images=[image("PNG")])
    assert world.quota_refunded == world.quota_taken == [world.end_user.id if signed_in else None]
