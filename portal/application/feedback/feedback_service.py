"""Accept App feedback from guests and signed-in End users (ROO-374)."""

import asyncio
import io
from datetime import UTC, datetime
from uuid import UUID, uuid7

from PIL import Image

from portal.application.content.commands import UploadFileCommand
from portal.application.feedback.commands import SubmitFeedbackCommand
from portal.application.feedback.results import FeedbackReceiptResult
from portal.domain.app.ports import EndUserRepositoryPort, PreferencesRepositoryPort
from portal.domain.content.constants import FilePurpose
from portal.domain.feedback.constants import FEEDBACK_IMAGE_MAX_BYTES, FEEDBACK_IMAGE_MAX_EDGE, FEEDBACK_MAX_IMAGES, FeedbackErrorCode
from portal.domain.feedback.entities import Feedback
from portal.domain.feedback.ports import FeedbackFilesPort, FeedbackQuotaPort, FeedbackRepositoryPort
from portal.exceptions.responses import BadRequestException, EntityTooLargeException, TooManyRequestsException, UnauthorizedException
from portal.libs.decorators.sentry_tracer import distributed_trace

_IMAGE_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


class FeedbackService:
    def __init__(
        self,
        feedback_repository: FeedbackRepositoryPort,
        end_user_repository: EndUserRepositoryPort,
        preferences_repository: PreferencesRepositoryPort,
        feedback_files: FeedbackFilesPort,
    ):
        self._repository = feedback_repository
        self._end_user_repository = end_user_repository
        self._preferences_repository = preferences_repository
        self._files = feedback_files

    @distributed_trace()
    async def submit(self, *, auth_user_id: UUID | None, command: SubmitFeedbackCommand, quota: FeedbackQuotaPort) -> FeedbackReceiptResult:
        """Store one complete submission. Only a valid one that does not fail on our side uses the daily quota."""
        uploads = await asyncio.to_thread(self._check_images, command.images)
        user_id, user_name = await self._identity(auth_user_id)
        if not await quota.take(user_id):
            raise TooManyRequestsException(detail="Daily feedback limit reached", error_code=FeedbackErrorCode.DAILY_LIMIT_REACHED.value)
        feedback = Feedback(**command.model_dump(exclude={"images"}), id=uuid7(), user_id=user_id, user_name=user_name, created_at=datetime.now(UTC))
        try:
            await self._repository.insert(feedback)
            # Files go last: storage does not roll back with the transaction, so nothing may fail after them.
            if uploads:
                await self._files.store_feedback_files(feedback.id, uploads)
        except Exception:
            await quota.refund(user_id)
            raise
        return FeedbackReceiptResult(id=feedback.id, created_at=feedback.created_at)

    async def _identity(self, auth_user_id: UUID | None) -> tuple[UUID | None, str | None]:
        if auth_user_id is None:
            return None, None
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        preferences = await self._preferences_repository.get_by_user_id(end_user.id)
        return end_user.id, preferences.display_name if preferences else None

    @classmethod
    def _check_images(cls, images: list[bytes]) -> list[UploadFileCommand]:
        if len(images) > FEEDBACK_MAX_IMAGES:
            raise BadRequestException(detail=f"Attach at most {FEEDBACK_MAX_IMAGES} images", error_code=FeedbackErrorCode.TOO_MANY_IMAGES.value)
        if any(len(content) > FEEDBACK_IMAGE_MAX_BYTES for content in images):
            raise EntityTooLargeException(detail="An image exceeds 2 MB", error_code=FeedbackErrorCode.IMAGE_TOO_LARGE.value)
        return [cls._to_upload(position, content) for position, content in enumerate(images, start=1)]

    @staticmethod
    def _to_upload(position: int, content: bytes) -> UploadFileCommand:
        invalid = BadRequestException(
            detail=f"Image {position} must be a readable JPEG, PNG, or WebP of at most {FEEDBACK_IMAGE_MAX_EDGE} px per side",
            error_code=FeedbackErrorCode.IMAGE_INVALID.value,
        )
        try:
            with Image.open(io.BytesIO(content), formats=tuple(_IMAGE_EXTENSIONS)) as image:
                # Dimensions come from the header, so an oversized image is refused before it is decoded.
                readable = max(image.size) <= FEEDBACK_IMAGE_MAX_EDGE
                if readable:
                    image.load()
                image_format = image.format
        except Exception as exc:  # Decoders raise many types on malformed bytes; all mean the same to the caller.
            raise invalid from exc
        if not readable:
            raise invalid
        # The client's file name and declared type are untrusted, and a name can be private.
        return UploadFileCommand(
            filename=f"feedback-{position}.{_IMAGE_EXTENSIONS[image_format]}",
            content=content,
            content_type=Image.MIME[image_format],
            purpose=FilePurpose.FEEDBACK,
        )
