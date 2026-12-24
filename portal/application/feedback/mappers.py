"""Mappers between feedback serializers and application commands/results."""

from portal.application.feedback.commands import FeedbackListQuery, SubmitFeedbackCommand, UpdateFeedbackCommand
from portal.application.feedback.results import FeedbackDetailResult, FeedbackPageResult, FeedbackReceiptResult
from portal.domain.feedback.constants import FEEDBACK_IMAGE_MAX_BYTES, FEEDBACK_MAX_IMAGES
from portal.serializers.admin.v1.feedback import AdminFeedbackDetail, AdminFeedbackPages, AdminFeedbackQuery, AdminFeedbackUpdate
from portal.serializers.apis.v1.feedback import FeedbackReceiptResponse, SubmitFeedbackRequest


async def submit_feedback_to_command(request: SubmitFeedbackRequest) -> SubmitFeedbackCommand:
    # One image and one byte past the limits are enough for the service to refuse the rest unread.
    images = [await image.read(FEEDBACK_IMAGE_MAX_BYTES + 1) for image in request.images[: FEEDBACK_MAX_IMAGES + 1]]
    return SubmitFeedbackCommand(**request.model_dump(exclude={"images"}), images=images)


def feedback_receipt_to_api(result: FeedbackReceiptResult) -> FeedbackReceiptResponse:
    return FeedbackReceiptResponse(id=result.id, created_at=result.created_at)


def feedback_query_to_command(query: AdminFeedbackQuery) -> FeedbackListQuery:
    return FeedbackListQuery(**query.model_dump())


def feedback_page_to_api(result: FeedbackPageResult) -> AdminFeedbackPages:
    return AdminFeedbackPages.model_validate(result.model_dump())


def feedback_detail_to_api(result: FeedbackDetailResult) -> AdminFeedbackDetail:
    return AdminFeedbackDetail.model_validate(result.model_dump())


def feedback_update_to_command(request: AdminFeedbackUpdate) -> UpdateFeedbackCommand:
    return UpdateFeedbackCommand(**request.model_dump(exclude_unset=True))
