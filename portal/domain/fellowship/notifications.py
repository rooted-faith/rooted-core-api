"""Per-Fellowship notification categories, preference gates, and the destination/type contract (ROO-143).

Preferences belong to one End user/Fellowship pair. Delivery (ROO-150) runs after the change
commits: it re-reads current memberships, picks recipients with `notification_recipients`, applies
`push_allowed`, and sends `FellowshipNotificationEvent.push_data`. Ordinary Posts and Shares have no
type, and there is no read/unread inbox: a Notification is a push, not a stored message the App lists.
"""

from datetime import date
from enum import Enum
from typing import Callable, Optional, Sequence
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from portal.domain.fellowship.constants import FELLOWSHIP_MANAGER_ROLES, AudienceScope, GroupStatus, NotificationCategory, PublicationStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, FellowshipNotificationPreference, Publication
from portal.domain.fellowship.policies import holds_care_authority
from portal.domain.fellowship.publication_policies import can_read_responses, is_author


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
    # Owners and Admins: the Fellowship's applications to review.
    APPLICATIONS = "applications"
    # The applicant: their own applications and results, across Fellowships.
    MY_APPLICATIONS = "my_applications"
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
    # An approval's destination; `FellowshipNotificationEvent.destination` sends a rejection to MY_APPLICATIONS.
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
    NotificationDestination.MY_APPLICATIONS: frozenset({"applicationId"}),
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
    application_id: Optional[UUID] = None,
    destination: Optional[NotificationDestination] = None,
) -> dict[str, str]:
    """Build the push data (string values only, as FCM requires). Ids only: no names, titles, or care details.

    `destination` defaults to the type's own one.
    """
    destination = destination or NOTIFICATION_TYPES[notification_type].destination
    candidates = (("groupId", group_id), ("publicationId", publication_id), ("occurrenceDate", occurrence_date), ("applicationId", application_id))
    ids = {key: value for key, value in candidates if value is not None}
    required = _REQUIRED_KEYS[destination]
    allowed = required | _OPTIONAL_KEYS.get(destination, frozenset())
    if not required <= ids.keys() or not ids.keys() <= allowed:
        raise ValueError(f"{notification_type.value} opens {destination.value}, which takes {sorted(required)} and optionally {sorted(allowed - required)}")
    data = {"type": notification_type.value, "fellowshipId": str(fellowship_id), "destination": destination.value}
    data.update({key: value.isoformat() if isinstance(value, date) else str(value) for key, value in ids.items()})
    return data


class FellowshipNotificationEvent(BaseModel):
    """One committed Fellowship change that may push. Ids only: recipients are resolved from current state at delivery."""

    model_config = ConfigDict(frozen=True)

    type: NotificationType
    fellowship_id: UUID
    # Whoever made the change; never notified about their own action.
    actor_user_id: Optional[UUID] = None
    # The applicant, the member whose Group or role changed, or the care requester.
    subject_user_id: Optional[UUID] = None
    group_id: Optional[UUID] = None
    publication_id: Optional[UUID] = None
    occurrence_date: Optional[date] = None
    # `application.decided` only: picks the copy and the destination. Never part of the push data.
    approved: Optional[bool] = None
    # The rejected attempt; an approval opens the Fellowship and names no attempt.
    application_id: Optional[UUID] = None

    @property
    def spec(self) -> NotificationTypeSpec:
        return NOTIFICATION_TYPES[self.type]

    @property
    def destination(self) -> NotificationDestination:
        """The type's destination, except that a rejected applicant has no Fellowship to open."""
        if self.type == NotificationType.APPLICATION_DECIDED and self.approved is False:
            return NotificationDestination.MY_APPLICATIONS
        return self.spec.destination

    def push_data(self) -> dict[str, str]:
        return notification_data(
            self.type,
            fellowship_id=self.fellowship_id,
            group_id=self.group_id,
            publication_id=self.publication_id,
            occurrence_date=self.occurrence_date,
            application_id=self.application_id,
            destination=self.destination,
        )


def _care_managers(subject: Optional[FellowshipMember], members: Sequence[FellowshipMember]) -> list[FellowshipMember]:
    """The requester's other Group Leaders; Owners/Admins when there are none (Unassigned, or the requester leads alone)."""
    if subject is None:
        return []
    others = [member for member in members if member.user_id != subject.user_id]
    leaders = [member for member in others if subject.group_id is not None and member.group_id == subject.group_id and member.is_group_leader]
    return leaders or [member for member in others if _manages_fellowship(member)]


def _awaits_leader(group_id: Optional[UUID], members: Sequence[FellowshipMember], groups: Sequence[FellowshipGroup]) -> bool:
    group = next((item for item in groups if item.id == group_id), None)
    return group is not None and group.status == GroupStatus.ACTIVE and not any(member.group_id == group.id and member.is_group_leader for member in members)


def notification_recipients(
    event: FellowshipNotificationEvent, members: Sequence[FellowshipMember], *, groups: Sequence[FellowshipGroup], publication: Optional[Publication] = None
) -> list[FellowshipMember]:
    """Current members the event addresses, before preference gates; never the actor.

    `members` and `groups` are the Fellowship's current ones, read after the change committed, so someone
    who left or lost a role since is not addressed. Content events need the publication to still be
    active. The applicant (`APPLICANT`) has no membership to resolve; delivery addresses them directly.
    """
    audience = event.spec.audience
    subject = next((member for member in members if member.user_id == event.subject_user_id), None)
    if audience == NotificationAudience.OWNERS_AND_ADMINS:
        addressed = [member for member in members if _manages_fellowship(member)]
        if event.type == NotificationType.GROUP_AWAITING_LEADER and not _awaits_leader(event.group_id, members, groups):
            # Someone was appointed (or the Group archived) before delivery: nothing left to ask for.
            addressed = []
    elif audience == NotificationAudience.AFFECTED_MEMBER:
        addressed = [] if subject is None else [subject]
    elif audience == NotificationAudience.CARE_MANAGERS:
        addressed = _care_managers(subject, members)
    elif audience in (NotificationAudience.CONTENT_AUDIENCE, NotificationAudience.CONTENT_AUTHOR):
        if publication is None or publication.id != event.publication_id or publication.status != PublicationStatus.ACTIVE:
            return []
        audience_groups = [group for group in groups if group.id in set(publication.audience_group_ids)]
        if audience == NotificationAudience.CONTENT_AUDIENCE:
            # Group-addressed content pushes only to people in those Groups: Owners/Admins can read every
            # Group's content, but they are not its audience unless they belong to an addressed Group.
            addressed = [
                member
                for member in members
                if can_read_responses(member, publication, audience_groups)
                and (publication.audience_scope == AudienceScope.FELLOWSHIP or member.group_id in set(publication.audience_group_ids))
            ]
        else:
            addressed = [member for member in members if is_author(member, publication)]
    else:
        addressed = []
    return [member for member in addressed if member.user_id != event.actor_user_id]
