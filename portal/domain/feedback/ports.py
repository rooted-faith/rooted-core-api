"""App feedback domain ports."""

from typing import Protocol
from uuid import UUID

from portal.application.content.commands import UploadFileCommand
from portal.domain.feedback.entities import Feedback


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
