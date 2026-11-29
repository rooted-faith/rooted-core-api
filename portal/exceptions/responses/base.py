"""
Exception for APIs
"""

from typing import Any, Dict, Optional

from fastapi import HTTPException
from starlette import status


class ApiBaseException(HTTPException):
    """API Base Exception"""

    def __init__(self, status_code: int, detail: Any = None, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.debug_detail = kwargs.pop("debug_detail", None)
        self.error_code = kwargs.pop("error_code", None)
        self.context = kwargs.pop("context", None)

    def __str__(self):
        return self.detail or ""


class BadRequestException(ApiBaseException):
    """Bad Request Exception"""

    def __init__(self, detail: str = None, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, detail=detail, headers=headers, **kwargs)


class ParamError(BadRequestException):
    """Param Error"""


class NotFoundException(ApiBaseException):
    """
    Not Found Exception
    status_code: 404
    """

    def __init__(self, detail: str, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail=detail, headers=headers, **kwargs)


class ConflictErrorException(ApiBaseException):
    """
    Conflict Error Exception
    status_code: 409
    """

    def __init__(self, detail: str, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail, headers=headers, **kwargs)


class GoneException(ApiBaseException):
    """Gone Exception"""

    status_code: 410

    def __init__(self, detail: str, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_410_GONE, detail=detail, headers=headers, **kwargs)


class EntityTooLargeException(ApiBaseException):
    """
    Entity Too Large Exception
    status_code: 413
    """

    def __init__(self, detail: str = "Uploaded file size exceeds the limit", headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=detail, headers=headers, **kwargs)


class TooManyRequestsException(ApiBaseException):
    """
    Too Many Requests Exception
    status_code: 429
    """

    def __init__(self, detail: str = "Too many requests", headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail, headers=headers, **kwargs)


class NotImplementedException(ApiBaseException):
    """
    Not Implemented Exception
    status_code: 501
    """

    def __init__(self, detail: str, headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=detail, headers=headers, **kwargs)


class UpgradeRequiredException(ApiBaseException):
    """
    Upgrade Required Exception: the client build is below the supported minimum
    status_code: 426
    """

    def __init__(self, detail: str = "App update required", headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_426_UPGRADE_REQUIRED, detail=detail, headers=headers, **kwargs)


class ServiceUnavailableException(ApiBaseException):
    """
    Service Unavailable Exception
    status_code: 503
    """

    def __init__(self, detail: str = "Service unavailable", headers: Optional[Dict[str, Any]] = None, **kwargs):
        super().__init__(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail, headers=headers, **kwargs)
