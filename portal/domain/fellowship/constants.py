"""Fellowship domain constants."""

from enum import Enum
from typing import Optional
from uuid import UUID


class FellowshipDiscoverability(str, Enum):
    """Future search eligibility only; not content visibility."""

    PUBLIC = "public"
    PRIVATE = "private"


class FellowshipRole(str, Enum):
    """Fixed first-release Fellowship roles."""

    OWNER = "owner"
    ADMIN = "admin"
    GROUP_LEADER = "group_leader"
    MEMBER = "member"


class FellowshipErrorCode(str, Enum):
    """Machine-readable Fellowship error codes for clients."""

    COVENANT_REQUIRED = "FELLOWSHIP_COVENANT_REQUIRED"
    FULL = "FELLOWSHIP_FULL"
    NOT_FOUND = "FELLOWSHIP_NOT_FOUND"
    NOT_MEMBER = "FELLOWSHIP_NOT_MEMBER"
    ALREADY_MEMBER = "FELLOWSHIP_ALREADY_MEMBER"
    INVALID_DISCOVERABILITY = "FELLOWSHIP_INVALID_DISCOVERABILITY"
    PERMISSION_DENIED = "FELLOWSHIP_PERMISSION_DENIED"
    REENTRY_RESTRICTED = "FELLOWSHIP_REENTRY_RESTRICTED"
    INVITATION_NOT_FOUND = "FELLOWSHIP_INVITATION_NOT_FOUND"
    INVITATION_EXPIRED = "FELLOWSHIP_INVITATION_EXPIRED"
    INVITATION_REVOKED = "FELLOWSHIP_INVITATION_REVOKED"
    PERMANENT_INVITATION_EXISTS = "FELLOWSHIP_PERMANENT_INVITATION_EXISTS"
    INVALID_ADMISSION_POLICY = "FELLOWSHIP_INVALID_ADMISSION_POLICY"
    INVALID_INVITATION_VALIDITY = "FELLOWSHIP_INVALID_INVITATION_VALIDITY"
    APPLICATION_NOT_FOUND = "FELLOWSHIP_APPLICATION_NOT_FOUND"
    APPLICATION_PENDING = "FELLOWSHIP_APPLICATION_PENDING"
    APPLICATION_NOT_PENDING = "FELLOWSHIP_APPLICATION_NOT_PENDING"
    APPLICATION_NOT_REJECTED = "FELLOWSHIP_APPLICATION_NOT_REJECTED"
    INVALID_APPLICATION_STATUS = "FELLOWSHIP_INVALID_APPLICATION_STATUS"
    MEMBER_NOT_FOUND = "FELLOWSHIP_MEMBER_NOT_FOUND"
    INVALID_ROLE = "FELLOWSHIP_INVALID_ROLE"
    SELF_ROLE_CHANGE = "FELLOWSHIP_SELF_ROLE_CHANGE"
    SOLE_OWNER = "FELLOWSHIP_SOLE_OWNER"
    GROUP_NOT_FOUND = "FELLOWSHIP_GROUP_NOT_FOUND"
    GROUP_FULL = "FELLOWSHIP_GROUP_FULL"
    GROUP_ARCHIVED = "FELLOWSHIP_GROUP_ARCHIVED"
    GROUP_REQUIRED = "FELLOWSHIP_GROUP_REQUIRED"
    MEMBER_ALREADY_GROUPED = "FELLOWSHIP_MEMBER_ALREADY_GROUPED"
    LAST_GROUP_LEADER = "FELLOWSHIP_LAST_GROUP_LEADER"
    INVALID_GROUP_STATUS = "FELLOWSHIP_INVALID_GROUP_STATUS"
    SELF_REMOVAL = "FELLOWSHIP_SELF_REMOVAL"
    REENTRY_RESTRICTION_NOT_FOUND = "FELLOWSHIP_REENTRY_RESTRICTION_NOT_FOUND"
    PUBLICATION_NOT_FOUND = "FELLOWSHIP_PUBLICATION_NOT_FOUND"
    INVALID_PUBLICATION_KIND = "FELLOWSHIP_INVALID_PUBLICATION_KIND"
    INVALID_PUBLICATION_FILTER = "FELLOWSHIP_INVALID_PUBLICATION_FILTER"
    INVALID_AUDIENCE = "FELLOWSHIP_INVALID_AUDIENCE"
    PUBLICATION_HIDDEN = "FELLOWSHIP_PUBLICATION_HIDDEN"
    LESSON_DATE_NOT_ALLOWED = "FELLOWSHIP_LESSON_DATE_NOT_ALLOWED"
    PUBLICATION_NOT_PINNABLE = "FELLOWSHIP_PUBLICATION_NOT_PINNABLE"
    CARE_REQUEST_NOT_FOUND = "FELLOWSHIP_CARE_REQUEST_NOT_FOUND"
    INVALID_CARE_STATUS = "FELLOWSHIP_INVALID_CARE_STATUS"
    NOT_A_PRAYER_REQUEST = "FELLOWSHIP_NOT_A_PRAYER_REQUEST"
    INVALID_PRAYER_OUTCOME = "FELLOWSHIP_INVALID_PRAYER_OUTCOME"
    PRAYER_ANSWERED = "FELLOWSHIP_PRAYER_ANSWERED"
    COMMENT_NOT_FOUND = "FELLOWSHIP_COMMENT_NOT_FOUND"
    INVALID_GATHERING = "FELLOWSHIP_INVALID_GATHERING"
    GATHERING_DETAILS_NOT_ALLOWED = "FELLOWSHIP_GATHERING_DETAILS_NOT_ALLOWED"
    GATHERING_SCHEDULE_FIXED = "FELLOWSHIP_GATHERING_SCHEDULE_FIXED"
    NOT_A_ONE_TIME_GATHERING = "FELLOWSHIP_NOT_A_ONE_TIME_GATHERING"
    NOT_A_REGULAR_GATHERING = "FELLOWSHIP_NOT_A_REGULAR_GATHERING"
    USE_GATHERING_CHANGE = "FELLOWSHIP_USE_GATHERING_CHANGE"
    OCCURRENCE_NOT_FOUND = "FELLOWSHIP_OCCURRENCE_NOT_FOUND"
    CONFLICTING_GATHERING_RULE = "FELLOWSHIP_CONFLICTING_GATHERING_RULE"
    INVALID_OCCURRENCE_CHANGE = "FELLOWSHIP_INVALID_OCCURRENCE_CHANGE"
    INVALID_RSVP_ANSWER = "FELLOWSHIP_INVALID_RSVP_ANSWER"
    INVALID_VISIBILITY = "FELLOWSHIP_INVALID_VISIBILITY"
    PUBLIC_PUBLICATION_NOT_ALLOWED = "FELLOWSHIP_PUBLIC_PUBLICATION_NOT_ALLOWED"
    INVALID_OCCURRENCE_PAGE = "FELLOWSHIP_INVALID_OCCURRENCE_PAGE"
    INVALID_NOTIFICATION_CATEGORY = "FELLOWSHIP_INVALID_NOTIFICATION_CATEGORY"
    INVALID_REPORT_REASON = "FELLOWSHIP_INVALID_REPORT_REASON"
    OWN_PUBLICATION_REPORT = "FELLOWSHIP_OWN_PUBLICATION_REPORT"
    REPORT_NOT_FOUND = "FELLOWSHIP_REPORT_NOT_FOUND"
    INVALID_REPORT_STATUS = "FELLOWSHIP_INVALID_REPORT_STATUS"
    INVALID_REPORT_DECISION = "FELLOWSHIP_INVALID_REPORT_DECISION"
    REPORT_ALREADY_REVIEWED = "FELLOWSHIP_REPORT_ALREADY_REVIEWED"
    PUBLICATION_WITHDRAWN = "FELLOWSHIP_PUBLICATION_WITHDRAWN"


FELLOWSHIP_MANAGER_ROLES = frozenset({FellowshipRole.OWNER, FellowshipRole.ADMIN})

# Display name: new writes are 1–30 after trimming. The column stays String(100) for longer pre-ROO-191 names.
FELLOWSHIP_NAME_MAX_LENGTH = 30
FELLOWSHIP_DESCRIPTION_MAX_LENGTH = 300
# Optional legacy invitation label (ROO-192/ROO-221); column is String(40) nullable.
INVITATION_NAME_MAX_LENGTH = 40

# An Owner or Admin who joins a Group also holds Group Leader responsibility for it.
GROUP_LEADING_ROLES = frozenset({FellowshipRole.OWNER, FellowshipRole.ADMIN, FellowshipRole.GROUP_LEADER})


def leads_group(role: FellowshipRole, group_id: Optional[UUID]) -> bool:
    """Whether a membership with this role and Group carries Group Leader responsibility."""
    return group_id is not None and role in GROUP_LEADING_ROLES


class NotificationCategory(str, Enum):
    """One preference switch. Declaration order is the order clients show."""

    ANNOUNCEMENTS = "announcements"
    SCHEDULE_CHANGES = "schedule_changes"
    COMMENTS = "comments"
    PRAYERS = "prayers"
    GROUP_AND_ROLE_CHANGES = "group_and_role_changes"
    APPLICATIONS = "applications"
    AWAITING_GROUP_LEADER = "awaiting_group_leader"
    CARE_REQUESTS = "care_requests"


class DirectoryScope(str, Enum):
    """How much of the Member and Group directory a caller reads (ROO-190)."""

    FELLOWSHIP = "fellowship"
    GROUP = "group"
    NONE = "none"


class GroupStatus(str, Enum):
    """Operating or archived. An archived Group keeps its identity and history but has no members."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class MembershipEndReason(str, Enum):
    """Why a membership ended; stored as the soft-deleted row's delete_reason."""

    LEFT = "left"
    REMOVED = "removed"
    DISSOLVED = "dissolved"


# delete_reason of a dissolved Fellowship row (its memberships use MembershipEndReason.DISSOLVED).
FELLOWSHIP_DISSOLVED_REASON = "dissolved"


class CareRequestStatus(str, Enum):
    """A Member's own request for care; only the Member cancels it, and no manager action closes it."""

    OPEN = "open"
    CANCELLED = "cancelled"


class CareTrackingStatus(str, Enum):
    """Manager-originated follow-up, independent of whether the Member has an open request."""

    PENDING = "pending"
    FOLLOWING_UP = "following_up"
    COMPLETED = "completed"


# delete_reason when a care manager clears active tracking back to none (ROO-194).
CARE_TRACKING_CLEARED_REASON = "cleared"


class InvitationAdmissionPolicy(str, Enum):
    """Whether accepting an invitation admits directly or creates an application."""

    DIRECT = "direct"
    APPROVAL = "approval"


class InvitationValidity(str, Enum):
    """Invitation lifetime chosen by the inviter; 7 days is the default."""

    SEVEN_DAYS = "7d"
    THIRTY_DAYS = "30d"
    PERMANENT = "permanent"


INVITATION_VALIDITY_DAYS: dict[InvitationValidity, int | None] = {
    InvitationValidity.SEVEN_DAYS: 7,
    InvitationValidity.THIRTY_DAYS: 30,
    InvitationValidity.PERMANENT: None,
}


class InvitationStatus(str, Enum):
    """Server-computed invitation state; link and QR share it."""

    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


class ApplicationStatus(str, Enum):
    """Admission application lifecycle."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class FellowshipStanding(str, Enum):
    """What one Fellowship is to one person now, told only to that person."""

    MEMBER = "member"
    PENDING = "pending"
    REJECTED = "rejected"
    DISMISSED = "dismissed"
    WITHDRAWN = "withdrawn"
    # Left and removed share one value: the person is not told that someone removed them.
    MEMBERSHIP_ENDED = "membership_ended"
    DISSOLVED = "dissolved"
    # No relation, or no such Fellowship; the two are never told apart.
    UNAVAILABLE = "unavailable"


class AdmissionOutcome(str, Enum):
    """Result of accepting an invitation."""

    ADMITTED = "admitted"
    PENDING_APPROVAL = "pending_approval"


class InvitationViewerState(str, Enum):
    """The caller's relationship to an invitation's Fellowship."""

    CAN_JOIN = "can_join"
    MEMBER = "member"
    PENDING_APPLICATION = "pending_application"
    REENTRY_RESTRICTED = "reentry_restricted"


FELLOWSHIP_SETTING_NAMESPACE = "fellowship"
FELLOWSHIP_MAX_ACTIVE_MEMBERS_KEY = "max_active_members"
FELLOWSHIP_MAX_GROUP_MEMBERS_KEY = "max_group_members"
DEFAULT_FELLOWSHIP_MAX_ACTIVE_MEMBERS = 50
DEFAULT_FELLOWSHIP_MAX_GROUP_MEMBERS = 15


class PublicationKind(str, Enum):
    """Publications sharing one identity, audience, and comment contract."""

    POST = "post"
    SHARE = "share"
    ANNOUNCEMENT = "announcement"
    PRAYER = "prayer"
    GATHERING = "gathering"


# Only these kinds may ever be published for public reading (ROO-139); Prayer requests and Shares stay internal.
# Public reading also needs a Fellowship-wide audience and an Owner or Admin as publisher (`may_publish_publicly`).
PUBLIC_PUBLICATION_KINDS = frozenset({PublicationKind.POST, PublicationKind.ANNOUNCEMENT, PublicationKind.GATHERING})

# Kinds only Owners/Admins (any audience) and Group Leaders (their own Group) publish: announcing and organizing.
ORGANIZER_PUBLICATION_KINDS = frozenset({PublicationKind.ANNOUNCEMENT, PublicationKind.GATHERING})


class AudienceScope(str, Enum):
    """Explicit internal audience: the whole Fellowship, or one or more of its Groups."""

    FELLOWSHIP = "fellowship"
    GROUPS = "groups"


class PublicationVisibility(str, Enum):
    """Whether anyone, signed in or not, may read a reduced copy. Fixed at publication; never converted afterwards.

    Separate from the audience: a public publication is still Fellowship-wide inside the Fellowship, and a
    Fellowship's discoverability neither grants nor revokes it.
    """

    INTERNAL = "internal"
    PUBLIC = "public"


class PublicationStatus(str, Enum):
    """`withdrawn` is the author's removal; `hidden` is a manager's moderation. Neither rewrites the text."""

    ACTIVE = "active"
    HIDDEN = "hidden"
    WITHDRAWN = "withdrawn"


class PublicationOrder(str, Enum):
    """Ordering for `GET /publications`: publish order (default) or upcoming Gatherings by next start (ROO-228)."""

    PUBLISHED = "published"
    NEXT_START = "next_start"


PUBLICATION_TITLE_MAX_LENGTH = 120
PUBLICATION_BODY_MAX_LENGTH = 5000


class PrayerOutcome(str, Enum):
    """A Prayer request's outcome, set by its author. Answering is not withdrawal: an answered request stays readable."""

    ONGOING = "ongoing"
    ANSWERED = "answered"


PRAYER_ANSWER_NOTE_MAX_LENGTH = 1000


class CommentStatus(str, Enum):
    """`withdrawn` is the comment author's own removal; nobody reads it afterwards."""

    ACTIVE = "active"
    WITHDRAWN = "withdrawn"


COMMENT_BODY_MAX_LENGTH = 1000


class GatheringSchedule(str, Enum):
    """A Regular gathering repeats weekly and never takes RSVPs; a One-time gathering or activity has one date and does."""

    REGULAR = "regular"
    ONE_TIME = "one_time"


class Weekday(str, Enum):
    """The Regular gathering's weekday in its own time zone (never the viewer's)."""

    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"


class GatheringFormat(str, Enum):
    """In person needs a physical destination, online a join link, hybrid both."""

    IN_PERSON = "in_person"
    ONLINE = "online"
    HYBRID = "hybrid"


class GatheringDestinationMode(str, Enum):
    """How members reach an in-person place (ROO-236): copy a typed address, or open the organizer's map-share link."""

    ADDRESS = "address"
    LINK = "link"


class RsvpAnswer(str, Enum):
    """One person's answer to a One-time gathering; a new answer replaces the previous one."""

    ATTENDING = "attending"
    UNCERTAIN = "uncertain"
    UNAVAILABLE = "unavailable"


class OccurrenceExceptionKind(str, Enum):
    """A single Regular-gathering occurrence: cancelled, or overridden (reschedule / format / location)."""

    CANCELLED = "cancelled"
    OVERRIDE = "override"


class OccurrenceChangeAction(str, Enum):
    """What an organizer applies to one occurrence (ROO-137). Restore removes an exception explicitly."""

    RESCHEDULE = "reschedule"
    UPDATE = "update"
    CANCEL = "cancel"
    RESTORE = "restore"


GATHERING_TIME_ZONE_MAX_LENGTH = 64
GATHERING_DESTINATION_NAME_MAX_LENGTH = 120
GATHERING_ADDRESS_MAX_LENGTH = 300
GATHERING_ONLINE_URL_MAX_LENGTH = 2048
GATHERING_MAP_URL_MAX_LENGTH = 2048
GATHERING_OCCURRENCE_PREVIEW_WEEKS_DEFAULT = 8
GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX = 26
# Forward occurrence pages (ROO-185): default / bounds for `limit`.
OCCURRENCE_PAGE_LIMIT_DEFAULT = 10
OCCURRENCE_PAGE_LIMIT_MIN = 1
OCCURRENCE_PAGE_LIMIT_MAX = 50
# Next-start Gathering list (ROO-228): how far ahead to search for a Regular gathering's next non-cancelled occurrence.
GATHERING_NEXT_START_LOOKAHEAD_WEEKS = 52


class ReportReason(str, Enum):
    """Why a Member reports a publication (ROO-145, ROO-196). Declaration order is the order clients show."""

    SPAM = "spam"
    HARASSMENT = "harassment"
    HATE = "hate"
    SEXUAL_CONTENT = "sexual_content"
    VIOLENCE_OR_HARM = "violence_or_harm"
    PRIVACY_DISCLOSURE = "privacy_disclosure"
    OTHER = "other"


class ReportStatus(str, Enum):
    """A report waits `open` for one platform review; `dismissed` and `content_hidden` are final.

    A report never changes the publication by itself: only a reviewer's `hide` decision (or a Fellowship
    manager's own hide) does.
    """

    OPEN = "open"
    DISMISSED = "dismissed"
    CONTENT_HIDDEN = "content_hidden"


class ReportDecision(str, Enum):
    """A platform Admin User's review: leave the publication as it is, or hide the whole publication."""

    DISMISS = "dismiss"
    HIDE = "hide"


REPORT_DETAILS_MAX_LENGTH = 1000
REPORT_REVIEW_NOTE_MAX_LENGTH = 1000
