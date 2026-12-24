"""
Content file repository.
"""

from typing import Any, Optional
from uuid import UUID

import sqlalchemy as sa

from portal.application.content.commands import FilePagesQueryCommand
from portal.application.content.results import (
    FileAssociationBindingResult,
    FileBaseResult,
    FileCategoryStatsResult,
    FileDetailResult,
    FileGridItemResult,
    FileSummaryResult,
    SignedUrlFileByResourceResult,
)
from portal.domain.content.constants import FEEDBACK_RESOURCE_NAME, FilePurpose, FileStatus, MediaCategory
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models import ContentFile, ContentFileAssociation

_GENERAL_ASSOCIATION_JOIN = sa.and_(ContentFileAssociation.file_id == ContentFile.id, ContentFileAssociation.resource_name != FEEDBACK_RESOURCE_NAME)


class FileRepository:
    """SQLAlchemy-backed content file repository."""

    def __init__(self, session: Session):
        self._session = session

    def _general_select(self, *columns):
        return self._session.select(*columns).select_from(ContentFile).where(ContentFile.purpose == FilePurpose.GENERAL)

    def _base_select(self, *extra_columns):
        return self._general_select(
            *extra_columns,
            ContentFile.id,
            ContentFile.original_name,
            ContentFile.key,
            ContentFile.storage,
            ContentFile.bucket,
            ContentFile.region,
            ContentFile.content_type,
            ContentFile.extension,
            ContentFile.size_bytes,
            ContentFile.created_at,
        )

    def _detail_select(self):
        return self._general_select(
            ContentFile.id,
            ContentFile.original_name,
            ContentFile.key,
            ContentFile.storage,
            ContentFile.bucket,
            ContentFile.region,
            ContentFile.content_type,
            ContentFile.extension,
            ContentFile.size_bytes,
            ContentFile.checksum_md5,
            ContentFile.checksum_sha256,
            ContentFile.width,
            ContentFile.height,
            ContentFile.duration_seconds,
            ContentFile.status,
            ContentFile.version,
            ContentFile.is_public,
            ContentFile.source,
        )

    async def fetch_pages(self, command: FilePagesQueryCommand) -> tuple[list[FileGridItemResult], int]:
        items, count = await (
            self._base_select()
            .where(ContentFile.status != FileStatus.DELETED)
            .where(command.keyword is not None, lambda: ContentFile.original_name.ilike(f"%{command.keyword}%"))
            .where(command.media_category == MediaCategory.IMAGES, lambda: ContentFile.content_type.ilike("image/%"))
            .where(
                command.media_category == MediaCategory.FILES, lambda: sa.or_(ContentFile.content_type.is_(None), ~ContentFile.content_type.ilike("image/%"))
            )
            .order_by_with(tables=[ContentFile], order_by=command.order_by, descending=command.descending)
            .limit(command.page_size)
            .offset(command.page * command.page_size)
            .fetchpages(no_order_by=False, as_model=FileGridItemResult)
        )
        return items, count

    async def fetch_summary(self) -> FileSummaryResult:
        count_col = sa.func.count(ContentFile.id).label("count")
        size_col = sa.func.coalesce(sa.func.sum(ContentFile.size_bytes), 0).label("size_bytes")

        images_row = await (
            self._general_select(count_col, size_col)
            .where(ContentFile.status != FileStatus.DELETED)
            .where(ContentFile.content_type.ilike("image/%"))
            .fetchrow()
        )
        files_row = await (
            self._general_select(count_col, size_col)
            .where(ContentFile.status != FileStatus.DELETED)
            .where(sa.or_(ContentFile.content_type.is_(None), ~ContentFile.content_type.ilike("image/%")))
            .fetchrow()
        )
        images = FileCategoryStatsResult(count=int((images_row or {}).get("count") or 0), size_bytes=int((images_row or {}).get("size_bytes") or 0))
        files = FileCategoryStatsResult(count=int((files_row or {}).get("count") or 0), size_bytes=int((files_row or {}).get("size_bytes") or 0))
        return FileSummaryResult(
            images=images, files=files, total=FileCategoryStatsResult(count=images.count + files.count, size_bytes=images.size_bytes + files.size_bytes)
        )

    async def get_by_id(self, file_id: UUID) -> Optional[FileDetailResult]:
        return await self._detail_select().where(ContentFile.id == file_id).where(ContentFile.status != FileStatus.DELETED).fetchrow(as_model=FileDetailResult)

    async def get_by_sha256(self, checksum_sha256: str) -> Optional[FileDetailResult]:
        return await (
            self._detail_select()
            .where(ContentFile.checksum_sha256 == checksum_sha256)
            .where(ContentFile.status != FileStatus.DELETED)
            .fetchrow(as_model=FileDetailResult)
        )

    async def get_by_md5_size_content_type(self, checksum_md5: str, size_bytes: int, content_type: str) -> Optional[FileDetailResult]:
        return await (
            self._detail_select()
            .where(ContentFile.checksum_md5 == checksum_md5)
            .where(ContentFile.size_bytes == size_bytes)
            .where(ContentFile.content_type == content_type)
            .where(ContentFile.status != FileStatus.DELETED)
            .fetchrow(as_model=FileDetailResult)
        )

    async def insert_file(self, payload: dict[str, Any]) -> None:
        await self._session.insert(ContentFile).values(payload).on_conflict_do_nothing(index_elements=["bucket", "key"]).execute()

    async def mark_uploaded(self, file_id: UUID, purpose: FilePurpose) -> int:
        result = (
            await self._session.update(ContentFile)
            .values(status=FileStatus.UPLOADED)
            .where(ContentFile.id == file_id)
            .where(ContentFile.purpose == purpose)
            .execute()
        )
        return affected_rows(result)

    async def mark_deleted_by_ids(self, file_ids: list[UUID]) -> int:
        if not file_ids:
            return 0
        result = (
            await self._session.update(ContentFile)
            .values(status=FileStatus.DELETED)
            .where(ContentFile.id.in_(file_ids))
            .where(ContentFile.purpose == FilePurpose.GENERAL)
            .execute()
        )
        return affected_rows(result)

    async def list_by_ids(self, file_ids: list[UUID]) -> list[FileBaseResult]:
        if not file_ids:
            return []
        return await self._base_select().where(ContentFile.id.in_(file_ids)).fetch(as_model=FileBaseResult) or []

    async def list_active_by_ids(self, file_ids: list[UUID]) -> list[FileBaseResult]:
        if not file_ids:
            return []
        return (
            await self._base_select().where(ContentFile.id.in_(file_ids)).where(ContentFile.status != FileStatus.DELETED).fetch(as_model=FileBaseResult) or []
        )

    @staticmethod
    def _general_association_scope():
        return sa.and_(
            ContentFileAssociation.resource_name != FEEDBACK_RESOURCE_NAME,
            ContentFileAssociation.file_id.in_(sa.select(ContentFile.id).where(ContentFile.purpose == FilePurpose.GENERAL)),
        )

    async def replace_associations(self, resource_id: UUID, resource_name: Optional[str], file_ids: list[UUID]) -> bool:
        resource_kind = resource_name or ""
        if resource_kind == FEEDBACK_RESOURCE_NAME:
            return False
        if file_ids:
            available = (
                await self._general_select(ContentFile.id).where(ContentFile.id.in_(file_ids)).where(ContentFile.status != FileStatus.DELETED).fetchvals()
            )
            if set(available) != set(file_ids):
                return False

        await (
            self._session.delete(ContentFileAssociation)
            .where(self._general_association_scope())
            .where(ContentFileAssociation.resource_id == resource_id)
            .where(ContentFileAssociation.resource_name == resource_kind)
            .execute()
        )
        if not file_ids:
            return True
        await self._insert_associations(resource_id, resource_kind, file_ids)
        return True

    async def _insert_associations(self, resource_id: UUID, resource_name: str, file_ids: list[UUID]) -> None:
        rows = [{"file_id": file_id, "resource_id": resource_id, "resource_name": resource_name, "sequence": index} for index, file_id in enumerate(file_ids)]
        await self._session.insert(ContentFileAssociation).values(rows).execute()

    async def link_feedback_files(self, feedback_id: UUID, file_ids: list[UUID]) -> None:
        await self._insert_associations(feedback_id, FEEDBACK_RESOURCE_NAME, file_ids)

    async def fetch_by_resource_id(self, resource_id: UUID, resource_name: Optional[str] = None) -> list[FileGridItemResult]:
        items = await (
            self._base_select()
            .join(ContentFileAssociation, _GENERAL_ASSOCIATION_JOIN)
            .where(ContentFileAssociation.resource_id == resource_id)
            .where(resource_name is not None, lambda: ContentFileAssociation.resource_name == resource_name)
            .where(ContentFile.status != FileStatus.DELETED)
            .order_by(ContentFileAssociation.sequence.asc())
            .fetch(as_model=FileGridItemResult)
        )
        return items or []

    async def fetch_associations_by_resource_ids(self, resource_ids: list[UUID], resource_name: Optional[str] = None) -> list[SignedUrlFileByResourceResult]:
        if not resource_ids:
            return []
        items = await (
            self._base_select(ContentFileAssociation.resource_id)
            .join(ContentFileAssociation, _GENERAL_ASSOCIATION_JOIN)
            .where(ContentFileAssociation.resource_id.in_(resource_ids))
            .where(resource_name is not None, lambda: ContentFileAssociation.resource_name == resource_name)
            .where(ContentFile.status != FileStatus.DELETED)
            .order_by(ContentFileAssociation.sequence.asc())
            .fetch(as_model=SignedUrlFileByResourceResult)
        )
        return items or []

    async def fetch_association_preview_by_file_ids(self, file_ids: list[UUID], locale_id: Optional[UUID]) -> list[FileAssociationBindingResult]:
        if not file_ids:
            return []
        display_name = sa.cast(ContentFileAssociation.resource_id, sa.String)
        items = await (
            self._general_select(
                ContentFileAssociation.file_id,
                ContentFileAssociation.resource_name.label("resource_kind"),
                ContentFileAssociation.resource_id,
                display_name.label("display_name"),
                sa.false().label("is_deleted"),
            )
            .join(ContentFileAssociation, _GENERAL_ASSOCIATION_JOIN)
            .where(ContentFileAssociation.file_id.in_(file_ids))
            .order_by(ContentFileAssociation.file_id, ContentFileAssociation.sequence.asc())
            .fetch(as_model=FileAssociationBindingResult)
        )
        return items or []

    async def delete_associations_by_file_ids(self, file_ids: list[UUID]) -> list[UUID]:
        if not file_ids:
            return []
        scope = sa.and_(self._general_association_scope(), ContentFileAssociation.file_id.in_(file_ids))
        resource_ids = await self._session.select(ContentFileAssociation.resource_id).where(scope).fetchvals()
        await self._session.delete(ContentFileAssociation).where(scope).execute()
        return resource_ids or []
