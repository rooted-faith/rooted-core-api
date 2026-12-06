"""End-user constants: Preferences values and account error codes."""

from enum import Enum
from typing import Literal, TypeAlias

WeekStart: TypeAlias = Literal["sunday", "monday"]

# Fixed manual-testing End users for dev/stg operational reset (ROO-224 / ROO-226).
FIXED_TEST_END_USERS: tuple[tuple[str, str], ...] = tuple((f"test{index:03d}@test.local", f"Test User {index:02d}") for index in range(1, 11))
FIXED_TEST_END_USER_LOCALE_CODE = "zh-TW"
FIXED_TEST_END_USER_BIBLE_VERSION_ID = "1392"


class AccountErrorCode(str, Enum):
    """Machine-readable End-user account error codes for clients."""

    OWNS_FELLOWSHIPS = "ACCOUNT_OWNS_FELLOWSHIPS"
