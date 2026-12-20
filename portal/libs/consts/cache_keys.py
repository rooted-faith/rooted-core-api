"""
Constants for Cache keys
"""

from portal.config import settings


class CacheExpiry:
    """
    Cache expiry times in seconds
    """

    HOUR = 3600
    DAY = 86400
    WEEK = 604800
    MONTH = 2592000
    YEAR = 31536000


class CacheKeys:
    """Build Redis keys from an unqualified resource and optional attributes."""

    NAMESPACE = "rooted"

    def __init__(self, resource: str):
        if not resource or ":" in resource:
            raise ValueError("Expected an unqualified Redis resource")
        self.resource = f"{self.NAMESPACE}:{settings.ENV}:{resource}"
        self.attributes = []

    def build(self) -> str:
        parts = "".join(self.attributes).rstrip(":")
        return f"{self.resource}:{parts}" if parts else self.resource

    def add_attribute(self, attribute: str, separator: str = ":") -> "CacheKeys":
        """
        add_attribute
        :param attribute:
        :param separator:
        :return:
        """
        self.attributes.extend([attribute, separator])
        return self
