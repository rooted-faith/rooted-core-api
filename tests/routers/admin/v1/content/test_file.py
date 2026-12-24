"""ROO-373: general media permissions never include Feedback images."""

from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from portal.application.content.commands import UpdateFileAssociationCommand, UploadFileCommand
from portal.application.content.results import FileBaseResult
from portal.domain.content.constants import FilePurpose
from portal.exceptions.responses import BadRequestException
from tests.fixtures.content_files import media, rolled_back_db_session  # noqa: F401


@pytest.mark.asyncio
async def test_identical_uploads_only_reuse_general_files(media):
    client, service, storage = media
    png = BytesIO()
    Image.frombytes("RGB", (2, 2), uuid4().bytes[:12]).save(png, "PNG")
    content = png.getvalue()
    command = UploadFileCommand(filename="screenshot.png", content=content, purpose=FilePurpose.FEEDBACK)
    first = await service.upload_file(command)
    upload = {"file": ("ordinary.png", content, "image/png")}
    general = await client.post("upload", files=upload)
    assert general.status_code == 201, general.text
    assert general.json()["id"] != str(first.id)
    second = await service.upload_file(command)
    assert str(second.id) not in {str(first.id), general.json()["id"]}
    assert (await client.post("upload", files=upload)).json() == {"id": general.json()["id"], "duplicate": True}
    batch = await client.post("batch_upload", files={"files": upload["file"]})
    assert batch.json()["uploaded_files"] == [{"id": general.json()["id"]}]
    assert len(storage.objects) == 3
    assert {f"feedback/{first.id}.png", f"feedback/{second.id}.png"} <= storage.objects.keys()


@pytest.mark.asyncio
async def test_unlinked_feedback_is_absent_from_picker_totals_and_signing(media):
    client, service, storage = media
    keyword = uuid4().hex
    general = await service.upload_file(UploadFileCommand(filename=f"{keyword}.png", content=uuid4().bytes))
    before = (await client.get("summary")).json()
    private = await service.upload_file(
        UploadFileCommand(filename=f"{keyword}-secret.png", content=uuid4().bytes, purpose=FilePurpose.FEEDBACK, is_public=True)
    )

    page = await client.get("pages", params={"keyword": keyword, "media_category": "images", "page_size": 1})
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 1
    [item] = page.json()["items"]
    assert item["id"] == str(general.id)
    assert item["url"] == await service.get_signed_url(file_id=general.id)
    assert storage.signed == {item["key"]}
    assert (await client.get("summary")).json() == before
    assert await service.get_signed_url(file_id=private.id) is None
    assert [row.id for row in await service.list_active_files_by_ids([private.id, general.id])] == [general.id]


@pytest.mark.asyncio
async def test_general_access_rejects_mismatched_resources_and_untrusted_signing_metadata(media, rolled_back_db_session):
    client, service, storage = media
    general = await service.upload_file(UploadFileCommand(filename="ordinary.png", content=uuid4().bytes))
    private = await service.upload_file(UploadFileCommand(filename="private.png", content=uuid4().bytes, purpose=FilePurpose.FEEDBACK))
    resource_id = uuid4()
    await service.update_file_association(UpdateFileAssociationCommand(resource_name="article", resource_id=resource_id, file_ids=[general.id]))
    # Simulate a stale link and a Feedback resource with the same UUID as an article.
    await rolled_back_db_session.execute(
        "INSERT INTO content.file_association (file_id, resource_id, resource_name, sequence) VALUES "
        "($1, $2, 'article', 1), ($1, $2, 'feedback', 0), ($3, $2, 'feedback', 1)",
        private.id,
        resource_id,
        general.id,
    )
    preview = await client.post("association-preview", json={"ids": [str(private.id), str(general.id)]})
    assert [(item["fileId"], item["resourceKind"]) for item in preview.json()["items"]] == [(str(general.id), "article")]
    [item] = await service.get_files_by_resource_id(resource_id)
    assert item.id == general.id
    assert await service.get_signed_urls_by_resource_ids([resource_id]) == {resource_id: [item.url]}
    assert await service.get_files_by_resource_id(resource_id, "feedback") == []
    assert await service.get_signed_urls_by_resource_ids([resource_id], "feedback") == {}
    guessed = FileBaseResult(id=private.id, original_name="private.png", storage="test", bucket="test", region="test", key=f"feedback/{private.id}.png")
    assert await service.get_signed_url(file=guessed) is None
    assert storage.signed == {item.key}

    await rolled_back_db_session.execute("DELETE FROM content.file_association WHERE file_id = $1", private.id)
    assert await service.get_signed_url(file_id=private.id) is None
    assert await service.list_active_files_by_ids([private.id]) == []


@pytest.mark.asyncio
async def test_association_replacement_rejects_the_whole_invalid_selection(media):
    _, service, _ = media
    general = await service.upload_file(UploadFileCommand(filename="article.png", content=uuid4().bytes))
    private = await service.upload_file(UploadFileCommand(filename="private.png", content=uuid4().bytes, purpose=FilePurpose.FEEDBACK))
    resource_id = uuid4()
    command = UpdateFileAssociationCommand(resource_name="article", resource_id=resource_id, file_ids=[general.id])
    await service.update_file_association(command)
    for invalid_id in (private.id, uuid4()):
        with pytest.raises(BadRequestException):
            await service.update_file_association(command.model_copy(update={"file_ids": [invalid_id, general.id]}))
    with pytest.raises(BadRequestException):
        await service.update_file_association(command.model_copy(update={"resource_name": "feedback"}))
    assert [item.id for item in await service.get_files_by_resource_id(resource_id)] == [general.id]
    await service.update_file_association(command.model_copy(update={"file_ids": []}))
    assert await service.get_files_by_resource_id(resource_id) == []


@pytest.mark.asyncio
async def test_bulk_delete_ignores_private_and_unknown_ids(media):
    client, service, storage = media
    private = await service.upload_file(UploadFileCommand(filename="private.png", content=uuid4().bytes, purpose=FilePurpose.FEEDBACK))
    private_objects = storage.objects.copy()
    general = await service.upload_file(UploadFileCommand(filename="article.png", content=uuid4().bytes))
    await service.update_file_association(UpdateFileAssociationCommand(resource_name="article", resource_id=uuid4(), file_ids=[general.id]))

    for unavailable in (private.id, uuid4()):
        response = await client.request("DELETE", "bulk", json={"ids": [str(unavailable)]})
        assert response.status_code == 400
    ids = [str(private.id), str(general.id), str(uuid4())]
    deleted = await client.request("DELETE", "bulk", json={"ids": ids})
    assert deleted.json() == {"successCount": 1, "failedItems": None}
    assert storage.objects == private_objects
    assert await service.get_signed_url(file_id=general.id) is None
    assert (await client.post("association-preview", json={"ids": ids})).json() == {"items": []}


@pytest.mark.asyncio
async def test_general_key_in_another_bucket_cannot_delete_feedback_bytes(media, rolled_back_db_session):
    client, service, storage = media
    await service.upload_file(UploadFileCommand(filename="private.png", content=uuid4().bytes, purpose=FilePurpose.FEEDBACK))
    private_objects = storage.objects.copy()
    [key] = private_objects
    legacy_id = uuid4()
    # A legacy writer omits purpose. Keys are unique only within a bucket.
    await rolled_back_db_session.execute(
        "INSERT INTO content.file (id, original_name, key, bucket, storage, region, status, version, created_by, updated_by) "
        "VALUES ($1, 'legacy.png', $2, 'legacy', 'test', 'test', 1, 1, 'test', 'test')",
        legacy_id,
        key,
    )
    [ordinary] = await service.list_active_files_by_ids([legacy_id])
    assert ordinary.id == legacy_id
    result = await client.request("DELETE", "bulk", json={"ids": [str(legacy_id)]})
    assert result.json()["successCount"] == 0
    assert storage.objects == private_objects
