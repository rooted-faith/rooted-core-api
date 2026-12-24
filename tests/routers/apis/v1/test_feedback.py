"""ROO-374: App feedback submissions through the assembled public API, real PostgreSQL, and controlled object storage."""

from io import BytesIO
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from dependency_injector import providers
from httpx import ASGITransport, AsyncClient
from PIL import Image

from portal.application.feedback import feedback_service
from portal.apps import get_public_application
from portal.domain.content.ports import FileStorageError
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS, attach_rate_limiters, create_memory_rate_limiters
from portal.libs.logger import logger
from portal.libs.rate_limit.gateway import RateLimiterGateway
from portal.libs.sentry.scrubbing import WITHHELD_MESSAGE, safe_exception_text
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401
from tests.middlewares.test_core_request_healthz import _AllowAllAppSupportService
from tests.routers.apis.v1.test_app_support import MEMBER_ID, VALID_TOKEN, _StubJwtProvider, _StubLocaleService, _StubUserReadService

URL = "/api/v1/feedback"
MEMBER = {"Authorization": f"Bearer {VALID_TOKEN}"}
DISPLAY_NAME = "Original name"
MAX_IMAGE_BYTES = 2 * 1024 * 1024


class RequestSessions:
    """Request sessions over the test transaction: a rollback undoes that request only."""

    def __init__(self, session):
        self._session = session

    async def execute(self, *args, **kwargs):
        return await self._session.execute(*args, **kwargs)

    def __call__(self):
        return self

    def __getattr__(self, name):
        return getattr(self._session, name)

    async def commit(self):
        await self._session.execute("SAVEPOINT request")

    async def rollback(self):
        await self._session.execute("ROLLBACK TO SAVEPOINT request")

    async def close(self):
        return None


class PrivateBucket:
    storage_name = "r2"
    bucket = "rooted-test"
    region = "auto"
    blob_prefix = "feedback"
    cache_signed_urls = False

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.uploads = 0
        self.fail_on_upload: int | None = None

    async def put_object(self, *, key, body, **kwargs):
        self.uploads += 1
        # The object lands before the error: a timed-out upload may still have been stored.
        self.objects[key] = body
        if self.uploads == self.fail_on_upload:
            raise FileStorageError("R2 upload failed")

    async def delete_objects(self, keys):
        return [key for key in keys if self.objects.pop(key, None) is not None]


class Api:
    def __init__(self, container, session):
        self.db = session
        self.bucket = PrivateBucket()
        container.db_session.override(providers.Object(RequestSessions(session)))
        container.locale_service.override(providers.Object(_StubLocaleService()))
        container.app_support_service.override(providers.Object(_AllowAllAppSupportService()))
        container.jwt_provider.override(providers.Object(_StubJwtProvider()))
        container.user_read_service.override(providers.Object(_StubUserReadService()))
        container.admin.content.feedback_storage.override(providers.Object(self.bucket))
        self.app = get_public_application(container)
        attach_rate_limiters(self.app, RateLimiterGateway(memory_limiters=create_memory_rate_limiters()))
        api_app = next(route.app for route in self.app.routes if getattr(route, "path", None) == "/api")
        api_app.dependency_overrides.update({limiter.dependency: lambda: None for limiter in WRITE_RATE_LIMITERS})

    async def submit(self, *, images=(), headers=None, ip="203.0.113.5", **changes):
        fields = {
            "category": "problem",
            "content": "The reader closes when I change chapters.",
            "app_version": "1.2.0",
            "build_number": "128",
            "platform": "ios",
            "os_version": "26.1",
            "device_model": "iPhone17,1",
            "locale": "zh-TW",
        } | changes
        parts = [(name, (None, value)) for name, value in fields.items() if value is not None]
        parts += [("images", (f"IMG_{index}.png", content, "image/png")) for index, content in enumerate(images)]
        transport = ASGITransport(app=self.app, client=(ip, 40000), raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(URL, files=parts, headers=headers)

    async def stored(self, response) -> dict:
        assert response.status_code == 201, response.text
        return dict(await self.db.fetchrow("SELECT * FROM app.feedback WHERE id = $1", UUID(response.json()["id"])))

    async def counts(self) -> tuple[int, int, int]:
        return tuple(
            [
                await self.db.fetchval(f"SELECT count(*) FROM {source}")
                for source in ("app.feedback", "content.file WHERE purpose = 'feedback'", "content.file_association WHERE resource_name = 'feedback'")
            ]
        )

    async def add_member(self) -> UUID:
        await self.db.execute("INSERT INTO auth.user (id, email, created_by, updated_by) VALUES ($1, $2, 'test', 'test')", MEMBER_ID, f"{uuid4()}@example.com")
        user_id = await self.db.fetchval("INSERT INTO app.user (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", MEMBER_ID)
        await self.db.execute(
            "INSERT INTO app.user_preferences (user_id, display_name, created_by, updated_by) VALUES ($1, $2, 'test', 'test')", user_id, DISPLAY_NAME
        )
        await self.db.execute("SAVEPOINT request")
        return user_id


@pytest_asyncio.fixture
async def api(container, rolled_back_db_session):
    if await rolled_back_db_session.fetchval("SELECT to_regclass('app.feedback')") is None:
        pytest.skip("app.feedback is not migrated yet (docs/migrations/roo-374-app-feedback-checklist.md)")
    await rolled_back_db_session.execute("SAVEPOINT request")
    return Api(container, rolled_back_db_session)


def image(kind: str = "PNG", size: tuple[int, int] = (3, 2)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, f"#{uuid4().hex[:6]}").save(output, kind)
    return output.getvalue()


@pytest.mark.asyncio
async def test_guest_submission_is_stored_as_new_without_identity(api):
    response = await api.submit(content="  Bigger text, please \n", category="suggestion")

    row = await api.stored(response)
    assert set(response.json()) == {"id", "createdAt"}
    assert row["id"].version == 7
    assert row["created_at"] is not None and row["updated_at"] is not None
    expected = {
        "category": "suggestion",
        "content": "Bigger text, please",
        "status": "new",
        "email": None,
        "user_id": None,
        "user_name": None,
        "internal_note": None,
        "updated_by": None,
        "app_version": "1.2.0",
        "build_number": "128",
        "platform": "ios",
        "os_version": "26.1",
        "device_model": "iPhone17,1",
        "locale": "zh-TW",
    }
    assert {name: row[name] for name in expected} == expected


@pytest.mark.asyncio
async def test_signed_in_identity_is_a_trusted_snapshot(api):
    user_id = await api.add_member()
    response = await api.submit(headers=MEMBER, email="other@example.com")

    await api.db.execute("DELETE FROM app.user_preferences WHERE user_id = $1", user_id)
    await api.db.execute("DELETE FROM app.user WHERE id = $1", user_id)
    row = await api.stored(response)
    assert (row["user_id"], row["user_name"], row["email"]) == (user_id, DISPLAY_NAME, "other@example.com")

    forged = await api.submit(user_id=str(uuid4()))
    assert forged.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("email", [None, "", "   "])
async def test_a_cleared_email_is_never_restored_from_the_account(api, email):
    await api.add_member()
    row = await api.stored(await api.submit(headers=MEMBER, email=email, images=[image()]))

    assert row["email"] is None
    writers = await api.db.fetchrow("SELECT created_by, updated_by FROM content.file WHERE purpose = 'feedback' ORDER BY created_at DESC LIMIT 1")
    assert "reader" not in (writers["created_by"], writers["updated_by"])


@pytest.mark.asyncio
async def test_an_invalid_token_is_not_treated_as_a_guest(api):
    before = await api.counts()
    response = await api.submit(headers={"Authorization": "Bearer expired"})

    assert response.status_code == 401
    assert await api.counts() == before


@pytest.mark.asyncio
async def test_images_are_private_ordered_and_never_deduplicated(api):
    first, second = image("PNG"), image("JPEG")
    row = await api.stored(await api.submit(images=[first, second, first]))

    files = await api.db.fetch(
        "SELECT f.*, a.sequence FROM content.file_association a JOIN content.file f ON f.id = a.file_id"
        " WHERE a.resource_name = 'feedback' AND a.resource_id = $1 ORDER BY a.sequence",
        row["id"],
    )
    assert [api.bucket.objects[file["key"]] for file in files] == [first, second, first]
    assert len({file["id"] for file in files}) == 3
    # The type comes from the bytes; every upload above claimed to be a PNG.
    assert [(file["content_type"], file["extension"]) for file in files] == [("image/png", "png"), ("image/jpeg", "jpg"), ("image/png", "png")]
    for file in files:
        assert file["key"] == f"feedback/{file['id']}.{file['extension']}"
        assert (file["purpose"], file["source"], file["is_public"], file["storage"], file["status"]) == ("feedback", 1, False, "r2", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["problem", "suggestion", "content_error", "other"])
async def test_every_category_is_accepted(api, category):
    assert (await api.stored(await api.submit(category=category)))["category"] == category


@pytest.mark.asyncio
async def test_content_may_use_the_full_length(api):
    assert (await api.stored(await api.submit(content="字" * 2000)))["content"] == "字" * 2000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"category": None},
        {"category": "praise"},
        {"content": None},
        {"content": " \n\t "},
        {"content": "字" * 2001},
        {"content": "nul\x00byte"},
        {"email": "not an email"},
        {"platform": "web"},
        {"app_version": None},
        {"build_number": "1" * 33},
        {"locale": ""},
    ],
)
async def test_invalid_fields_store_nothing_and_do_not_use_the_quota(api, changes):
    before = await api.counts()
    for _ in range(6):
        response = await api.submit(images=[image()], **changes)
        assert response.status_code == 422, response.text

    assert await api.counts() == before
    assert api.bucket.objects == {}
    assert (await api.submit()).status_code == 201


def _broken_png() -> bytes:
    return image(size=(200, 200))[:-30]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("images", "status", "error_code"),
    [
        (lambda: [image()] * 4, 400, "FEEDBACK_TOO_MANY_IMAGES"),
        (lambda: [image(), image() + b"\0" * MAX_IMAGE_BYTES], 413, "FEEDBACK_IMAGE_TOO_LARGE"),
        (lambda: [image(), b"%PDF-1.7 not an image"], 400, "FEEDBACK_IMAGE_INVALID"),
        (lambda: [b"<svg xmlns='http://www.w3.org/2000/svg'/>"], 400, "FEEDBACK_IMAGE_INVALID"),
        (lambda: [image("GIF")], 400, "FEEDBACK_IMAGE_INVALID"),
        (lambda: [b""], 400, "FEEDBACK_IMAGE_INVALID"),
        (lambda: [_broken_png()], 400, "FEEDBACK_IMAGE_INVALID"),
        (lambda: [image(size=(2049, 1))], 400, "FEEDBACK_IMAGE_INVALID"),
    ],
)
async def test_invalid_images_store_nothing_and_do_not_use_the_quota(api, images, status, error_code):
    before = await api.counts()
    for _ in range(6):
        response = await api.submit(images=images())
        assert (response.status_code, response.json().get("error_code")) == (status, error_code)

    assert await api.counts() == before
    assert api.bucket.uploads == 0
    assert (await api.submit()).status_code == 201


@pytest.mark.asyncio
async def test_an_image_of_exactly_two_mebibytes_is_accepted(api):
    padded = image("JPEG", size=(2048, 2048))
    padded += b"\0" * (MAX_IMAGE_BYTES - len(padded))
    assert (await api.submit(images=[padded])).status_code == 201


@pytest.mark.asyncio
async def test_guests_get_five_submissions_per_ip_per_day(api):
    for _ in range(5):
        assert (await api.submit()).status_code == 201
    before = await api.counts()

    limited = await api.submit(images=[image()])

    assert (limited.status_code, limited.json()["error_code"]) == (429, "FEEDBACK_DAILY_LIMIT_REACHED")
    assert await api.counts() == before
    assert api.bucket.objects == {}
    assert (await api.submit(ip="203.0.113.6")).status_code == 201


@pytest.mark.asyncio
async def test_accounts_get_ten_submissions_per_day_from_any_ip_apart_from_guests(api):
    await api.add_member()
    for index in range(10):
        assert (await api.submit(headers=MEMBER, ip=f"203.0.113.{index + 1}")).status_code == 201

    limited = await api.submit(headers=MEMBER, ip="198.51.100.9")

    assert (limited.status_code, limited.json()["error_code"]) == (429, "FEEDBACK_DAILY_LIMIT_REACHED")
    assert (await api.submit(ip="203.0.113.1")).status_code == 201


@pytest.mark.asyncio
@pytest.mark.parametrize("failing_upload", [1, 2, 3])
async def test_storage_failure_leaves_no_submission_and_no_objects(api, failing_upload):
    before = await api.counts()
    api.bucket.fail_on_upload = failing_upload

    response = await api.submit(images=[image(), image(), image()])

    assert response.status_code == 503
    assert api.bucket.uploads == failing_upload
    assert api.bucket.objects == {}
    assert await api.counts() == before
    assert (await api.submit(images=[image()])).status_code == 201


@pytest.mark.asyncio
async def test_failures_on_our_side_do_not_use_the_quota(api):
    for _ in range(4):
        assert (await api.submit()).status_code == 201
    for _ in range(3):
        api.bucket.fail_on_upload = api.bucket.uploads + 1
        assert (await api.submit(images=[image()])).status_code == 503

    assert (await api.submit()).status_code == 201
    assert (await api.submit()).status_code == 429


@pytest.mark.asyncio
async def test_failure_to_link_images_leaves_no_submission_and_no_objects(api, mocker):
    before = await api.counts()
    mocker.patch(
        "portal.infrastructure.persistence.repositories.content.file_repository.FileRepository.link_feedback_files", side_effect=RuntimeError("database down")
    )

    response = await api.submit(images=[image(), image()])

    assert response.status_code == 500
    assert api.bucket.uploads == 2
    assert api.bucket.objects == {}
    assert await api.counts() == before


@pytest.mark.asyncio
async def test_unprovisioned_storage_refuses_images_but_accepts_text(api, container):
    def unprovisioned():
        raise FileStorageError("Incomplete R2 configuration")

    container.admin.content.feedback_storage.override(providers.Callable(unprovisioned))
    before = await api.counts()

    assert (await api.submit(images=[image()])).status_code == 503
    assert await api.counts() == before
    assert (await api.submit()).status_code == 201


@pytest.mark.asyncio
async def test_submitted_text_and_email_are_not_logged(api, mocker):
    info = mocker.spy(logger, "info")
    await api.stored(await api.submit(content="Private sentence", email="contact@example.com"))

    logged = str(info.call_args_list)
    assert URL in logged
    assert "Private sentence" not in logged and "contact@example.com" not in logged


@pytest.mark.asyncio
async def test_openapi_describes_a_multipart_request_with_binary_images(api):
    api_app = next(route.app for route in api.app.routes if getattr(route, "path", None) == "/api")
    schema = api_app.openapi()
    [(media_type, media)] = schema["paths"]["/v1/feedback"]["post"]["requestBody"]["content"].items()
    assert media_type == "multipart/form-data"
    fields = schema["components"]["schemas"][media["schema"]["$ref"].rsplit("/", 1)[1]]
    assert fields["properties"]["images"]["type"] == "array"
    assert "email" not in fields["required"] and "images" not in fields["required"]


def test_error_text_from_feedback_code_is_withheld_from_sentry():
    scope = {"__name__": feedback_service.__name__}
    exec("def fail():\n    raise RuntimeError('Private sentence')", scope)  # noqa: S102
    with pytest.raises(RuntimeError) as raised:
        scope["fail"]()
    assert safe_exception_text(raised.value) == WITHHELD_MESSAGE
