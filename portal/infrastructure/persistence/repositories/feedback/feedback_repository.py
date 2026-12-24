"""PostgreSQL persistence for App feedback and the Support queue."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import aliased

from portal.application.feedback.commands import FeedbackListQuery, UpdateFeedbackCommand
from portal.application.feedback.results import FeedbackItemResult
from portal.domain.content.constants import FEEDBACK_RESOURCE_NAME, FilePurpose, FileStatus, FileUploadSource
from portal.domain.feedback.entities import Feedback, FeedbackAttachment, FeedbackRecord
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models import ContentFile, ContentFileAssociation
from portal.models.app import AppFeedback


class FeedbackRepository:
    def __init__(self, session: Session):
        self._session = session

    async def insert(self, feedback: Feedback) -> None:
        await self._session.insert(AppFeedback).values(**feedback.model_dump(), updated_at=feedback.created_at).execute()

    async def list_feedback(self, query: FeedbackListQuery) -> tuple[list[FeedbackItemResult], int]:
        rows = self._session.select(
            AppFeedback.id,
            AppFeedback.category,
            AppFeedback.status,
            AppFeedback.content,
            AppFeedback.user_name,
            AppFeedback.email,
            AppFeedback.created_at,
            AppFeedback.updated_at,
        )
        if query.category is not None:
            rows = rows.where(AppFeedback.category == query.category)
        if query.status is not None:
            rows = rows.where(AppFeedback.status == query.status)
        if keyword := (query.keyword or "").strip():
            rows = rows.where(
                sa.or_(
                    AppFeedback.content.icontains(keyword, autoescape=True),
                    AppFeedback.user_name.icontains(keyword, autoescape=True),
                    AppFeedback.email.icontains(keyword, autoescape=True),
                )
            )
        return await (
            rows.order_by(AppFeedback.created_at.desc(), AppFeedback.id.desc())
            .limit(query.page_size)
            .offset(query.page * query.page_size)
            .fetchpages(as_model=FeedbackItemResult)
        )

    async def get_feedback(self, feedback_id: UUID) -> FeedbackRecord | None:
        return await self._session.select(AppFeedback).where(AppFeedback.id == feedback_id).fetchrow(as_model=FeedbackRecord)

    async def list_attachments(self, feedback_id: UUID) -> list[FeedbackAttachment]:
        # Feedback never deduplicates uploads. A second owner makes this association ambiguous.
        other = aliased(ContentFileAssociation)
        shared = (
            sa.select(other.id).where(other.file_id == ContentFile.id, other.resource_name == FEEDBACK_RESOURCE_NAME, other.resource_id != feedback_id).exists()
        )
        return await (
            self._session.select(ContentFile.bucket, ContentFile.key)
            .join(ContentFileAssociation, ContentFileAssociation.file_id == ContentFile.id)
            .where(ContentFileAssociation.resource_name == FEEDBACK_RESOURCE_NAME)
            .where(ContentFileAssociation.resource_id == feedback_id)
            .where(~shared)
            .where(ContentFile.purpose == FilePurpose.FEEDBACK)
            .where(ContentFile.source == FileUploadSource.APP)
            .where(ContentFile.is_public.is_(False))
            .where(ContentFile.status == FileStatus.UPLOADED)
            .where(ContentFile.storage == "r2")
            .order_by(ContentFileAssociation.sequence.asc(), ContentFile.id.asc())
            .fetch(as_model=FeedbackAttachment)
        )

    async def update_feedback(self, feedback_id: UUID, admin_user_id: UUID, command: UpdateFeedbackCommand) -> bool:
        result = await (
            self._session.update(AppFeedback)
            .where(AppFeedback.id == feedback_id)
            .values(**command.model_dump(exclude_unset=True), updated_by=admin_user_id, updated_at=sa.func.statement_timestamp())
            .execute()
        )
        return affected_rows(result) == 1
