"""End-user constants: Preferences values and account error codes."""

from enum import Enum
from typing import Literal, TypeAlias

WeekStart: TypeAlias = Literal["sunday", "monday"]


class AccountErrorCode(str, Enum):
    """Machine-readable End-user account error codes for clients."""

    OWNS_FELLOWSHIPS = "ACCOUNT_OWNS_FELLOWSHIPS"
