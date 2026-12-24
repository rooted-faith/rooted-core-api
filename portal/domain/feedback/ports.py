"""App feedback domain ports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from portal.domain.feedback.entities import Feedback, FeedbackAttachment, FeedbackRecord

if TYPE_CHECKING:
    from portal.application.content.commands import UploadFileCommand
    from portal.application.feedback.commands import FeedbackListQuery, UpdateFeedbackCommand
    from portal.application.feedback.results import FeedbackItemResult


class FeedbackRepositoryPort(Protocol):
    async def insert(self, feedback: Feedback) -> None: ...


class FeedbackFilesPort(Protocol):
    async def store_feedback_files(self, feedback_id: UUID, commands: list[UploadFileCommand]) -> None:
        """Store and link every file in order, or raise and leave no stored object behind."""
        ...


class FeedbackQuotaPort(Protocol):
    async def take(self, user_id: UUID | None) -> bool:
        """Use one daily submission of this End user, or of the calling guest when None. False when none is left."""
        ...

    async def refund(self, user_id: UUID | None) -> None:
        """Give back the submission that take() used. Must not raise, so the original failure is reported."""
        ...


class AdminFeedbackRepositoryPort(Protocol):
    async def list_feedback(self, query: FeedbackListQuery) -> tuple[list[FeedbackItemResult], int]: ...

    async def get_feedback(self, feedback_id: UUID) -> FeedbackRecord | None: ...

    async def list_attachments(self, feedback_id: UUID) -> list[FeedbackAttachment]: ...

    async def update_feedback(self, feedback_id: UUID, admin_user_id: UUID, command: UpdateFeedbackCommand) -> bool: ...
