from typing import Protocol

from portal.domain.app_support.constants import AppPlatform, AppSupportEnforcement
from portal.domain.app_support.entities import AppSupportPolicy


class AppSupportPolicySource(Protocol):
    """Operational policy and enforcement mode for the environment this process runs in."""

    @property
    def environment(self) -> str: ...

    async def get(self, platform: AppPlatform) -> AppSupportPolicy | None:
        """The valid policy for the platform, or None when it is missing, invalid, or cannot be read."""
        ...

    async def get_enforcement(self) -> AppSupportEnforcement:
        """The effective mode, read at call time. Never raises: an invalid or unreadable mode is ENFORCED (fail closed)."""
        ...
