"""App feedback constants (ROO-374)."""

from enum import StrEnum

FEEDBACK_CONTENT_MAX_LENGTH = 2000
FEEDBACK_MAX_IMAGES = 3
FEEDBACK_IMAGE_MAX_BYTES = 2 * 1024 * 1024
FEEDBACK_IMAGE_MAX_EDGE = 2048
FEEDBACK_ACCOUNT_DAILY_LIMIT = 10
FEEDBACK_GUEST_DAILY_LIMIT = 5


class FeedbackCategory(StrEnum):
    PROBLEM = "problem"
    SUGGESTION = "suggestion"
    CONTENT_ERROR = "content_error"
    OTHER = "other"


class FeedbackStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class FeedbackErrorCode(StrEnum):
    TOO_MANY_IMAGES = "FEEDBACK_TOO_MANY_IMAGES"
    IMAGE_TOO_LARGE = "FEEDBACK_IMAGE_TOO_LARGE"
    IMAGE_INVALID = "FEEDBACK_IMAGE_INVALID"
    DAILY_LIMIT_REACHED = "FEEDBACK_DAILY_LIMIT_REACHED"
