"""Review App feedback in the platform support queue."""

from collections.abc import Callable
from math import ceil
from uuid import UUID

from portal.application.feedback.commands import FeedbackListQuery, UpdateFeedbackCommand
from portal.application.feedback.results import FeedbackAttachmentResult, FeedbackDetailResult, FeedbackPageResult
from portal.domain.content.ports import FileStorageError, FileStoragePort
from portal.domain.feedback.ports import AdminFeedbackRepositoryPort
from portal.exceptions.responses import NotFoundException
from portal.libs.decorators.sentry_tracer import distributed_trace


class AdminFeedbackService:
    def __init__(self, repository: AdminFeedbackRepositoryPort, storage: Callable[[], FileStoragePort]):
        self._repository = repository
        self._storage = storage

    @distributed_trace()
    async def list_feedback(self, query: FeedbackListQuery) -> FeedbackPageResult:
        items, total = await self._repository.list_feedback(query)
        return FeedbackPageResult(items=items, page=query.page, page_size=query.page_size, total=total, total_pages=ceil(total / query.page_size))

    @distributed_trace()
    async def get_feedback(self, feedback_id: UUID) -> FeedbackDetailResult:
        record = await self._repository.get_feedback(feedback_id)
        if record is None:
            raise NotFoundException(detail="Feedback not found")

        attachments = []
        for file in await self._repository.list_attachments(feedback_id):
            try:
                url = await self._storage().generate_signed_read_url(key=file.key, bucket=file.bucket, expiry_seconds=300)
            except FileStorageError:
                # Preserve the image position and the rest of the submission if one preview is unavailable.
                url = None
            attachments.append(FeedbackAttachmentResult(signed_url=url))
        return FeedbackDetailResult(**record.model_dump(), attachments=attachments)

    @distributed_trace()
    async def update_feedback(self, *, feedback_id: UUID, admin_user_id: UUID, command: UpdateFeedbackCommand) -> None:
        if not await self._repository.update_feedback(feedback_id, admin_user_id, command):
            raise NotFoundException(detail="Feedback not found")
