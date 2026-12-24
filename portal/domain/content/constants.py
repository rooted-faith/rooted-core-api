"""
Content domain constants and enums.
"""

from enum import IntEnum, StrEnum

CONTENT_FILE_TABLE = "file"
FEEDBACK_RESOURCE_NAME = "feedback"
CONTENT_LEGAL_DOCUMENT_TABLE = "legal_document"


class MediaCategory(StrEnum):
    """File list category filter."""

    IMAGES = "images"
    FILES = "files"


class FilePurpose(StrEnum):
    """Access boundary assigned when the file is created."""

    GENERAL = "general"
    FEEDBACK = "feedback"


class FileStatus(IntEnum):
    """File upload / processing status."""

    UPLOADING = 0
    UPLOADED = 1
    PROCESSING = 2
    PROCESSED = 3
    FAILED = 4
    DELETED = 5


class FileUploadSource(IntEnum):
    """Where the file was uploaded from."""

    ADMIN = 0
    APP = 1


class ProductCode(StrEnum):
    """Built-in Product codes that own Legal Documents."""

    PORTAL = "portal"


class LegalDocumentKind(StrEnum):
    """Legal Document Kind (identity with Product, not display title)."""

    TERMS_OF_SERVICE = "terms_of_service"
    PRIVACY_POLICY = "privacy_policy"


class ContentErrorCode(StrEnum):
    """Machine-readable content admin error codes for clients."""

    LEGAL_DOCUMENT_NOT_FOUND = "CONTENT_LEGAL_DOCUMENT_NOT_FOUND"
    LEGAL_DOCUMENT_EXISTS = "CONTENT_LEGAL_DOCUMENT_EXISTS"
    LEGAL_DOCUMENT_IN_RECYCLE_BIN = "CONTENT_LEGAL_DOCUMENT_IN_RECYCLE_BIN"
