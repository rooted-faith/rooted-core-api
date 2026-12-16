"""Fellowship domain ports."""

from datetime import date, datetime
from typing import Optional, Protocol
from uuid import UUID

from portal.domain.fellowship.constants import (
    ApplicationStatus,
    AudienceScope,
    CareTrackingStatus,
    FellowshipRole,
    GatheringSchedule,
    InvitationAdmissionPolicy,
    MembershipEndReason,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
    ReportStatus,
    RsvpAnswer,
)
from portal.domain.fellowship.entities import (
    Fellowship,
    FellowshipApplication,
    FellowshipApplicationSummary,
    FellowshipCareRequest,
    FellowshipCareTracking,
    FellowshipGroup,
    FellowshipInvitation,
    FellowshipMember,
    FellowshipMembership,
    FellowshipMembershipSummary,
    FellowshipNotificationPreference,
    FellowshipReentryRestriction,
    FellowshipRelation,
    FellowshipReport,
    FellowshipReportRecord,
    Gathering,
    GatheringOccurrenceException,
    GatheringRuleVersion,
    Publication,
    PublicationComment,
    PublicationReader,
)
from portal.domain.fellowship.notifications import FellowshipNotificationEvent


class FellowshipRepositoryPort(Protocol):
    """Persistence for Fellowships and memberships."""

    async def insert_fellowship(self, payload: dict) -> None: ...

    async def get_by_id(self, fellowship_id: UUID) -> Optional[Fellowship]: ...

    async def update_fellowship(self, fellowship_id: UUID, values: dict) -> None:
        """Update Fellowship settings columns (name, description, discoverability)."""
        ...

    async def insert_membership(self, payload: dict) -> None: ...

    async def get_membership(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMembership]: ...

    async def get_membership_summary(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMembershipSummary]: ...

    async def list_for_user(self, user_id: UUID) -> list[FellowshipMembershipSummary]: ...

    async def count_active_members(self, fellowship_id: UUID) -> int: ...

    async def admit_member_atomically(
        self, *, fellowship_id: UUID, user_id: UUID, role: str, max_active_members: int, covenant_accepted_at: Optional[datetime], membership_id: UUID
    ) -> bool:
        """Insert membership when under capacity. Returns False when full."""
        ...

    async def accept_covenant(self, *, fellowship_id: UUID, user_id: UUID, accepted_at: datetime) -> Optional[FellowshipMembership]: ...

    async def lock_fellowship(self, fellowship_id: UUID) -> bool:
        """Lock an active Fellowship row until the transaction ends. Returns False when it does not exist.

        Every admission mutation takes this lock first, so capacity, duplicate-membership, and
        application checks read committed state and cannot interleave.
        """
        ...

    async def end_membership(self, *, membership_id: UUID, reason: MembershipEndReason) -> None:
        """Soft-delete one active membership; a later rejoin inserts a new row."""
        ...

    async def dissolve_fellowship(self, fellowship_id: UUID) -> None:
        """Soft-delete the Fellowship and end every active membership as dissolved."""
        ...


class FellowshipAdmissionRepositoryPort(Protocol):
    """Persistence for invitations, applications, and reentry restrictions."""

    async def insert_invitation(self, payload: dict) -> None: ...

    async def get_invitation(self, *, fellowship_id: UUID, invitation_id: UUID) -> Optional[FellowshipInvitation]: ...

    async def get_invitation_by_token(self, token: str) -> Optional[FellowshipInvitation]: ...

    async def list_active_invitations(self, fellowship_id: UUID, *, now: datetime) -> list[FellowshipInvitation]: ...

    async def get_active_permanent_invitation(self, *, fellowship_id: UUID, admission_policy: InvitationAdmissionPolicy) -> Optional[FellowshipInvitation]: ...

    async def revoke_invitation(self, *, invitation_id: UUID, revoked_at: datetime, revoked_by_user_id: UUID) -> None: ...

    async def increment_usage_count(self, invitation_id: UUID) -> None: ...

    async def insert_application(self, payload: dict) -> None: ...

    async def get_application(self, *, fellowship_id: UUID, application_id: UUID) -> Optional[FellowshipApplication]: ...

    async def get_application_of_user(self, *, application_id: UUID, user_id: UUID) -> Optional[FellowshipApplication]:
        """The person's own application in any Fellowship and status; another person's is None."""
        ...

    async def get_pending_application(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipApplication]: ...

    async def list_applications(self, *, fellowship_id: UUID, status: Optional[ApplicationStatus]) -> list[FellowshipApplication]: ...

    async def list_latest_applications_of_user(self, user_id: UUID) -> list[FellowshipApplicationSummary]:
        """The person's newest attempt at each existing Fellowship, in any status.

        Leaves out a Fellowship they belong to, and attempts older than any membership there,
        so leaving never brings back a result that admission already settled.
        Includes a dismissed attempt, so that hiding it cannot uncover an older one.
        """
        ...

    async def get_relation(self, *, fellowship_id: UUID, user_id: UUID) -> FellowshipRelation:
        """The person's newest membership (ended ones included) and newest application, read together.

        Also answers for a dissolved Fellowship; an unknown one gives a relation with neither.
        """
        ...

    async def decide_application(
        self, *, application_id: UUID, status: ApplicationStatus, decided_at: datetime, decided_by_user_id: Optional[UUID]
    ) -> None: ...

    async def dismiss_rejected_application(self, *, application_id: UUID, dismissed_at: datetime) -> None:
        """Hide one rejected result from its applicant. Keeps the first dismissal; any other status is left alone."""
        ...

    async def has_active_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID) -> bool: ...

    async def insert_reentry_restriction(self, payload: dict) -> None: ...

    async def list_reentry_restrictions(self, fellowship_id: UUID) -> list[FellowshipReentryRestriction]:
        """Active (not lifted) restrictions only."""
        ...

    async def lift_reentry_restriction(self, *, fellowship_id: UUID, user_id: UUID, lifted_at: datetime, lifted_by_user_id: UUID) -> bool:
        """Lift the active restriction. Returns False when there is none."""
        ...

    async def cancel_pending_applications(self, *, fellowship_id: UUID, decided_at: datetime) -> None: ...


class FellowshipGroupRepositoryPort(Protocol):
    """Persistence for Groups, Group affiliation, and Fellowship roles.

    Mutations run after `FellowshipRepositoryPort.lock_fellowship`, so counts read here are
    serialized with every other membership change in the same Fellowship.
    """

    async def insert_group(self, payload: dict) -> None: ...

    async def get_group(self, *, fellowship_id: UUID, group_id: UUID) -> Optional[FellowshipGroup]: ...

    async def list_groups(self, fellowship_id: UUID) -> list[FellowshipGroup]: ...

    async def list_members(self, fellowship_id: UUID) -> list[FellowshipMember]: ...

    async def get_member(self, *, fellowship_id: UUID, user_id: UUID) -> Optional[FellowshipMember]: ...

    async def count_group_members(self, group_id: UUID) -> int: ...

    async def count_group_leaders(self, group_id: UUID) -> int: ...

    async def update_member(self, *, membership_id: UUID, role: FellowshipRole, group_id: Optional[UUID]) -> None: ...

    async def archive_group(self, *, group_id: UUID, archived_at: datetime) -> None: ...

    async def release_group_members(self, group_id: UUID) -> None:
        """Make everyone in the Group Unassigned; a `group_leader` becomes `member`, Owners/Admins keep their role."""
        ...


class PublicationRepositoryPort(Protocol):
    """Persistence for publications, their audience Groups, Gathering arrangements, comments, prayer acknowledgements, and RSVPs.

    Nothing here reads journals, personal prayers, or Lesson notes: a Share is written explicitly by
    its author, never mirrored from private data.
    """

    async def insert_publication(self, publication: Publication) -> None:
        """Insert the publication, one audience row per Group, and a Gathering's arrangement."""
        ...

    async def get_publication(self, *, fellowship_id: UUID, publication_id: UUID) -> Optional[Publication]:
        """Any status, withdrawn included; the caller applies the read rule. Gatherings come with their arrangement and RSVP counts."""
        ...

    async def list_readable(
        self,
        *,
        reader: PublicationReader,
        kind: Optional[PublicationKind],
        pinned: Optional[bool],
        page: int,
        page_size: int,
        gathering_schedule: Optional[GatheringSchedule] = None,
        audience_scope: Optional[AudienceScope] = None,
        audience_group_id: Optional[UUID] = None,
        own: bool = False,
    ) -> tuple[list[Publication], int]:
        """One page of what `reader` may read, matching `can_read_publication`: pinned first, then newest first.

        Optional filters AND with the readable set before counting and paging.
        `gathering_schedule` narrows to Gatherings of that schedule.
        `audience_scope` / `audience_group_id` / `own` are the ROO-193 list filters.
        """
        ...

    async def list_readable_gatherings(
        self,
        *,
        reader: PublicationReader,
        pinned: Optional[bool],
        gathering_schedule: Optional[GatheringSchedule] = None,
        audience_scope: Optional[AudienceScope] = None,
        audience_group_id: Optional[UUID] = None,
        own: bool = False,
    ) -> list[Publication]:
        """All readable Gatherings matching the same visibility and list filters as `list_readable` (ROO-228)."""
        ...

    async def list_public(
        self, *, fellowship_id: UUID, kind: Optional[PublicationKind], gathering_schedule: Optional[GatheringSchedule], page: int, page_size: int
    ) -> tuple[list[Publication], int]:
        """One page of the Fellowship's publicly readable publications, matching `can_read_publicly`, in the shared order."""
        ...

    async def update_content(self, *, publication_id: UUID, title: Optional[str], body: str, lesson_date: Optional[date], edited_at: datetime) -> None: ...

    async def set_status(self, *, publication_id: UUID, status: PublicationStatus, changed_at: datetime, changed_by_user_id: Optional[UUID]) -> None:
        """Withdraw or hide; a withdrawn or hidden publication is also unpinned. A withdrawn one never changes again.

        `changed_by_user_id` is the End user who acted; None when a platform Admin User hid it (the report records who).
        """
        ...

    async def set_pinned(self, *, publication_id: UUID, pinned_at: Optional[datetime], pinned_by_user_id: Optional[UUID]) -> None: ...

    async def set_prayer_outcome(self, *, publication_id: UUID, outcome: PrayerOutcome, answered_at: Optional[datetime], answer_note: Optional[str]) -> None:
        """Active Prayer requests only."""
        ...

    async def add_prayer(self, *, publication_id: UUID, user_id: UUID) -> None:
        """Record that `user_id` prayed; a repeat, retry, or concurrent duplicate changes nothing (unique per pair in the database)."""
        ...

    async def prayed_publication_ids(self, *, user_id: UUID, publication_ids: list[UUID]) -> set[UUID]:
        """Which of these publications `user_id` has prayed for."""
        ...

    async def update_gathering(self, *, publication_id: UUID, gathering: Gathering) -> None:
        """Replace an active Gathering's arrangement; its schedule kind never changes."""
        ...

    async def list_rule_versions(self, publication_id: UUID) -> list[GatheringRuleVersion]:
        """Dated Regular-gathering rule versions, earliest effective date first (ROO-137). Empty for a gathering with none."""
        ...

    async def list_rule_versions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringRuleVersion]]:
        """Batch form of `list_rule_versions` keyed by publication id (ROO-228)."""
        ...

    async def list_occurrence_exceptions(self, publication_id: UUID) -> list[GatheringOccurrenceException]:
        """Explicit occurrence exceptions keyed by original local date (ROO-137)."""
        ...

    async def list_occurrence_exceptions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringOccurrenceException]]:
        """Batch form of `list_occurrence_exceptions` keyed by publication id (ROO-228)."""
        ...

    async def insert_rule_version(self, *, publication_id: UUID, fellowship_id: UUID, version: GatheringRuleVersion) -> None:
        """Add one dated rule version; earlier dates keep earlier arrangements. A conflicting effective date is caught before this."""
        ...

    async def upsert_occurrence_exception(self, *, publication_id: UUID, fellowship_id: UUID, exception: GatheringOccurrenceException) -> None:
        """Insert or replace the exception for its original date (unique per publication and original date)."""
        ...

    async def delete_occurrence_exception(self, *, publication_id: UUID, original_date: date) -> None:
        """Remove an exception, restoring the original occurrence; absent is harmless."""
        ...

    async def set_rsvp(self, *, publication_id: UUID, user_id: UUID, membership_id: UUID, answer: RsvpAnswer, answered_at: datetime) -> None:
        """Record the answer under the caller's current membership, replacing any earlier one (unique per End user and gathering)."""
        ...

    async def rsvp_answers(self, *, membership_id: UUID, publication_ids: list[UUID]) -> dict[UUID, RsvpAnswer]:
        """Answers given under this membership; one given before leaving and rejoining is not the caller's anymore."""
        ...

    async def insert_comment(self, comment: PublicationComment) -> None: ...

    async def get_comment(self, *, fellowship_id: UUID, publication_id: UUID, comment_id: UUID) -> Optional[PublicationComment]:
        """Any status; the caller applies the rule."""
        ...

    async def list_comments(self, *, publication_id: UUID, page: int, page_size: int) -> tuple[list[PublicationComment], int]:
        """One page of comments not withdrawn, oldest first."""
        ...

    async def withdraw_comment(self, *, comment_id: UUID, withdrawn_at: datetime) -> None: ...


class FellowshipCareRepositoryPort(Protocol):
    """Persistence for Member care requests and manager tracking, both keyed by membership.

    Reads see current memberships only: an ended membership takes its care records out of every
    view, and a rejoin starts with none. Mutations run after `FellowshipRepositoryPort.lock_fellowship`.
    """

    async def get_open_request(self, membership_id: UUID) -> Optional[FellowshipCareRequest]: ...

    async def insert_request(self, payload: dict) -> None: ...

    async def cancel_request(self, *, request_id: UUID, cancelled_at: datetime) -> None: ...

    async def acknowledge_request(self, *, request_id: UUID, acknowledged_at: datetime, acknowledged_by_user_id: UUID) -> None: ...

    async def get_tracking(self, membership_id: UUID) -> Optional[FellowshipCareTracking]: ...

    async def insert_tracking(self, payload: dict) -> None: ...

    async def update_tracking(self, *, tracking_id: UUID, status: CareTrackingStatus, updated_at: datetime, updated_by_user_id: UUID) -> None: ...

    async def clear_tracking(self, *, tracking_id: UUID) -> None:
        """Soft-delete the active tracking row so a later identify starts a new one."""
        ...

    async def list_open_requests(self, fellowship_id: UUID) -> list[FellowshipCareRequest]: ...

    async def list_tracking(self, fellowship_id: UUID) -> list[FellowshipCareTracking]: ...


class FellowshipNotificationPreferenceRepositoryPort(Protocol):
    """Persistence for one membership's notification preferences (ROO-143).

    Reads see current memberships only, so departure ends them and a rejoin starts from defaults.
    `None` means the member never changed anything: every switch is on. Writes run after
    `FellowshipRepositoryPort.lock_fellowship`.
    """

    async def get_preference(self, membership_id: UUID) -> Optional[FellowshipNotificationPreference]: ...

    async def save_preference(self, preference: FellowshipNotificationPreference) -> None:
        """Insert the membership's row or replace every switch on it."""
        ...

    async def list_preferences(self, fellowship_id: UUID) -> list[FellowshipNotificationPreference]:
        """Stored rows of the Fellowship's current memberships; a membership with none uses the defaults."""
        ...


class FellowshipNotificationPublisherPort(Protocol):
    """Hand a committed change to push delivery (ROO-150)."""

    def publish(self, event: FellowshipNotificationEvent) -> None:
        """Queue the event to be delivered only after the current transaction commits.

        Never sends before the commit, never raises, and never makes the change itself fail:
        delivery problems are logged and recorded on the Notification, not reported to the caller.
        """
        ...


class NullFellowshipNotificationPublisher:
    """Publishes nothing: for callers wired without push delivery."""

    def publish(self, event: FellowshipNotificationEvent) -> None:
        return None


class FellowshipCapacitySettingsPort(Protocol):
    """Read Fellowship capacity from system settings."""

    async def get_max_active_members(self) -> int: ...

    async def get_max_group_members(self) -> int: ...


class PrimaryFellowshipStorePort(Protocol):
    """Account-synced Primary Fellowship preference."""

    async def get_primary_fellowship_id(self, user_id: UUID) -> Optional[UUID]: ...

    async def set_primary_fellowship_id(self, user_id: UUID, fellowship_id: Optional[UUID]) -> None: ...

    async def clear_primary_fellowship(self, *, fellowship_id: UUID, user_id: Optional[UUID] = None) -> None:
        """Clear the preference wherever it names this Fellowship: for one End user, or for everyone when `user_id` is None."""
        ...


class FellowshipReportRepositoryPort(Protocol):
    """Persistence for reports on publications (ROO-145). Nothing here changes a publication."""

    async def insert_report(self, report: FellowshipReport) -> FellowshipReport:
        """Insert an open report, or return the reporter's report already open on the same publication.

        Retries and concurrent duplicates never add a second open report (unique per pair in the database).
        """
        ...

    async def get_report(self, report_id: UUID) -> Optional[FellowshipReportRecord]: ...

    async def list_reports(self, *, status: ReportStatus, page: int, page_size: int) -> tuple[list[FellowshipReportRecord], int]:
        """One page of the platform queue: open reports oldest first, reviewed ones most recently reviewed first."""
        ...

    async def resolve_report(self, *, report_id: UUID, status: ReportStatus, reviewed_at: datetime, admin_user_id: UUID, note: Optional[str]) -> bool:
        """Move one open report to `status`. Returns False when it is no longer open (someone reviewed it first)."""
        ...

    async def resolve_open_reports(
        self, *, publication_id: UUID, status: ReportStatus, reviewed_at: datetime, admin_user_id: UUID, note: Optional[str]
    ) -> None:
        """Move every report still open on the publication to `status` (a hide answers them all)."""
        ...
