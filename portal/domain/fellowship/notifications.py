"""Per-Fellowship notification categories, preference gates, and the destination/type contract (ROO-143).

Preferences belong to one End user/Fellowship pair. Delivery is a later slice: it picks recipients
by `NotificationAudience`, re-reads their current membership, applies `push_allowed`, and sends
`notification_data` as the push data. Ordinary Posts and Shares have no type, and there is no
read/unread inbox: a Notification is a push, not a stored message the App lists.
"""

from datetime import date
from enum import Enum
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, NotificationCategory
from portal.domain.fellowship.entities import FellowshipMember, FellowshipNotificationPreference
from portal.domain.fellowship.policies import holds_care_authority


def _manages_fellowship(member: FellowshipMember) -> bool:
    return member.role in FELLOWSHIP_MANAGER_ROLES


# Management categories and who receives them; every other category is for everyone.
_MANAGEMENT_CATEGORIES: dict[NotificationCategory, Callable[[FellowshipMember], bool]] = {
    NotificationCategory.APPLICATIONS: _manages_fellowship,
    NotificationCategory.AWAITING_GROUP_LEADER: _manages_fellowship,
    NotificationCategory.CARE_REQUESTS: holds_care_authority,
}


def eligible_categories(member: FellowshipMember) -> list[NotificationCategory]:
    """Categories this membership's current role may see and receive, in display order."""
    return [category for category in NotificationCategory if _MANAGEMENT_CATEGORIES.get(category, lambda _: True)(member)]


def push_allowed(member: FellowshipMember, preference: FellowshipNotificationPreference, category: NotificationCategory) -> bool:
    """The per-Fellowship gate. OS permission and active Devices are checked separately by delivery."""
    return not preference.paused and category in eligible_categories(member) and preference.is_enabled(category)


class NotificationAudience(str, Enum):
    """Who receives a type, resolved from current state when the event commits."""

    OWNERS_AND_ADMINS = "owners_and_admins"
    APPLICANT = "applicant"
    AFFECTED_MEMBER = "affected_member"
    CONTENT_AUDIENCE = "content_audience"
    CONTENT_AUTHOR = "content_author"
    # The requester's Group Leaders, or the Owners/Admins when the requester has no Group.
    CARE_MANAGERS = "care_managers"


class NotificationDestination(str, Enum):
    """The App screen a notification opens. The App rechecks access when it opens one."""

    FELLOWSHIP = "fellowship"
    APPLICATIONS = "applications"
    GROUP = "group"
    PUBLICATION = "publication"
    GATHERING = "gathering"
    CARE_RECORDS = "care_records"


class NotificationType(str, Enum):
    """One push-worthy Fellowship event; the value is the `type` in the push data."""

    APPLICATION_SUBMITTED = "application.submitted"
    APPLICATION_DECIDED = "application.decided"
    MEMBER_GROUP_CHANGED = "member.group_changed"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    GROUP_AWAITING_LEADER = "group.awaiting_leader"
    ANNOUNCEMENT_PUBLISHED = "announcement.published"
    GATHERING_PUBLISHED = "gathering.published"
    GATHERING_SCHEDULE_CHANGED = "gathering.schedule_changed"
    GATHERING_CANCELLED = "gathering.cancelled"
    COMMENT_CREATED = "comment.created"
    PRAYER_RECEIVED = "prayer.received"
    CARE_REQUESTED = "care.requested"


class NotificationTypeSpec(BaseModel):
    """How one type is gated, addressed, and opened."""

    model_config = ConfigDict(frozen=True)

    # None: not gated by Fellowship preferences. Only the application outcome: the applicant had no
    # membership when they applied, and an approved applicant's new membership starts with defaults.
    category: Optional[NotificationCategory]
    audience: NotificationAudience
    destination: NotificationDestination
    # Lock-screen copy must not reveal what the event is about.
    generic_copy: bool = False


NOTIFICATION_TYPES: dict[NotificationType, NotificationTypeSpec] = {
    NotificationType.APPLICATION_SUBMITTED: NotificationTypeSpec(
        category=NotificationCategory.APPLICATIONS, audience=NotificationAudience.OWNERS_AND_ADMINS, destination=NotificationDestination.APPLICATIONS
    ),
    NotificationType.APPLICATION_DECIDED: NotificationTypeSpec(
        category=None, audience=NotificationAudience.APPLICANT, destination=NotificationDestination.FELLOWSHIP
    ),
    NotificationType.MEMBER_GROUP_CHANGED: NotificationTypeSpec(
        category=NotificationCategory.GROUP_AND_ROLE_CHANGES, audience=NotificationAudience.AFFECTED_MEMBER, destination=NotificationDestination.FELLOWSHIP
    ),
    NotificationType.MEMBER_ROLE_CHANGED: NotificationTypeSpec(
        category=NotificationCategory.GROUP_AND_ROLE_CHANGES, audience=NotificationAudience.AFFECTED_MEMBER, destination=NotificationDestination.FELLOWSHIP
    ),
    NotificationType.GROUP_AWAITING_LEADER: NotificationTypeSpec(
        category=NotificationCategory.AWAITING_GROUP_LEADER, audience=NotificationAudience.OWNERS_AND_ADMINS, destination=NotificationDestination.GROUP
    ),
    NotificationType.ANNOUNCEMENT_PUBLISHED: NotificationTypeSpec(
        category=NotificationCategory.ANNOUNCEMENTS, audience=NotificationAudience.CONTENT_AUDIENCE, destination=NotificationDestination.PUBLICATION
    ),
    NotificationType.GATHERING_PUBLISHED: NotificationTypeSpec(
        category=NotificationCategory.ANNOUNCEMENTS, audience=NotificationAudience.CONTENT_AUDIENCE, destination=NotificationDestination.GATHERING
    ),
    NotificationType.GATHERING_SCHEDULE_CHANGED: NotificationTypeSpec(
        category=NotificationCategory.SCHEDULE_CHANGES, audience=NotificationAudience.CONTENT_AUDIENCE, destination=NotificationDestination.GATHERING
    ),
    NotificationType.GATHERING_CANCELLED: NotificationTypeSpec(
        category=NotificationCategory.SCHEDULE_CHANGES, audience=NotificationAudience.CONTENT_AUDIENCE, destination=NotificationDestination.GATHERING
    ),
    NotificationType.COMMENT_CREATED: NotificationTypeSpec(
        category=NotificationCategory.COMMENTS, audience=NotificationAudience.CONTENT_AUTHOR, destination=NotificationDestination.PUBLICATION
    ),
    NotificationType.PRAYER_RECEIVED: NotificationTypeSpec(
        category=NotificationCategory.PRAYERS, audience=NotificationAudience.CONTENT_AUTHOR, destination=NotificationDestination.PUBLICATION
    ),
    NotificationType.CARE_REQUESTED: NotificationTypeSpec(
        category=NotificationCategory.CARE_REQUESTS,
        audience=NotificationAudience.CARE_MANAGERS,
        destination=NotificationDestination.CARE_RECORDS,
        generic_copy=True,
    ),
}

# Push data keys each destination requires, and the ones it may add.
_REQUIRED_KEYS: dict[NotificationDestination, frozenset[str]] = {
    NotificationDestination.FELLOWSHIP: frozenset(),
    NotificationDestination.APPLICATIONS: frozenset(),
    NotificationDestination.GROUP: frozenset({"groupId"}),
    NotificationDestination.PUBLICATION: frozenset({"publicationId"}),
    NotificationDestination.GATHERING: frozenset({"publicationId"}),
    NotificationDestination.CARE_RECORDS: frozenset(),
}
_OPTIONAL_KEYS: dict[NotificationDestination, frozenset[str]] = {NotificationDestination.GATHERING: frozenset({"occurrenceDate"})}


def notification_data(
    notification_type: NotificationType,
    *,
    fellowship_id: UUID,
    group_id: Optional[UUID] = None,
    publication_id: Optional[UUID] = None,
    occurrence_date: Optional[date] = None,
) -> dict[str, str]:
    """Build the push data (string values only, as FCM requires). Ids only: no names, titles, or care details."""
    destination = NOTIFICATION_TYPES[notification_type].destination
    ids = {key: value for key, value in (("groupId", group_id), ("publicationId", publication_id), ("occurrenceDate", occurrence_date)) if value is not None}
    required = _REQUIRED_KEYS[destination]
    allowed = required | _OPTIONAL_KEYS.get(destination, frozenset())
    if not required <= ids.keys() or not ids.keys() <= allowed:
        raise ValueError(f"{notification_type.value} opens {destination.value}, which takes {sorted(required)} and optionally {sorted(allowed - required)}")
    data = {"type": notification_type.value, "fellowshipId": str(fellowship_id), "destination": destination.value}
    data.update({key: value.isoformat() if isinstance(value, date) else str(value) for key, value in ids.items()})
    return data
