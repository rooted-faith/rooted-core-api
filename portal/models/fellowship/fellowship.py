"""Fellowship and membership tables under the fellowship schema."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app.user import AppUser
from portal.models.mixins import AuditMixin, DeletedMixin


class FellowshipFellowship(ModelBase, AuditMixin, DeletedMixin):
    """Invitation-based Fellowship community."""

    __extra_table_args__ = (
        sa.CheckConstraint("discoverability IN ('public', 'private')", name="discoverability"),
        {"comment": "Fellowship community. Public/private is future search eligibility only."},
    )

    name = Column(sa.String(100), nullable=False, comment="Fellowship display name")
    description = Column(sa.Text, nullable=True, comment="Optional introduction; null when unset or cleared (ROO-191)")
    discoverability = Column(
        sa.String(16), nullable=False, server_default="private", comment="Future search eligibility: public|private (not content visibility)"
    )


class FellowshipGroup(ModelBase, AuditMixin, DeletedMixin):
    """A Group within one Fellowship. Reorganization creates new Groups; old ones are archived, never reused."""

    __extra_table_args__ = (sa.UniqueConstraint("id", "fellowship_id"), {"comment": "Group (小組) inside a Fellowship; archived_at set by ROO-129 archival"})

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.fellowship")
    name = Column(sa.String(100), nullable=False, comment="Group display name")
    archived_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When archived; null while operating")


class FellowshipMembership(ModelBase, AuditMixin, DeletedMixin):
    """End-user participation in a Fellowship, with at most one Group."""

    __extra_table_args__ = (
        sa.CheckConstraint("role IN ('owner', 'admin', 'group_leader', 'member')", name="role"),
        sa.CheckConstraint("role <> 'group_leader' OR group_id IS NOT NULL", name="group_leader_has_group"),
        sa.ForeignKeyConstraint(["group_id", "fellowship_id"], [FellowshipGroup.id, FellowshipGroup.fellowship_id]),
        sa.Index("uq_membership_active_user", "fellowship_id", "user_id", unique=True, postgresql_where=sa.text("is_deleted = false")),
        sa.Index("uq_membership_one_owner", "fellowship_id", unique=True, postgresql_where=sa.text("role = 'owner' AND is_deleted = false")),
        {"comment": "Fellowship membership with covenant acceptance, fixed roles, and at most one Group"},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.fellowship")
    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to app.user.id (End user)")
    role = Column(sa.String(32), nullable=False, comment="owner|admin|group_leader|member")
    covenant_accepted_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When the member explicitly accepted the Covenant; null until accepted")
    group_id = Column(UUID, nullable=True, index=True, comment="Current Group (same Fellowship); null = Unassigned Member. Owner/Admin in a Group also lead it")


class FellowshipInvitation(ModelBase, AuditMixin, DeletedMixin):
    """Reusable Fellowship invitation; its link and QR code carry the same token."""

    __extra_table_args__ = (
        sa.CheckConstraint("admission_policy IN ('direct', 'approval')", name="admission_policy"),
        sa.CheckConstraint("validity IN ('7d', '30d', 'permanent')", name="validity"),
        sa.CheckConstraint("(validity = 'permanent') = (expires_at IS NULL)", name="expires_at_matches_validity"),
        sa.CheckConstraint("usage_count >= 0", name="usage_count_nonnegative"),
        sa.Index(
            "uq_invitation_active_permanent_policy",
            "fellowship_id",
            "admission_policy",
            unique=True,
            postgresql_where=sa.text("validity = 'permanent' AND revoked_at IS NULL AND is_deleted = false"),
        ),
        {"comment": "Fellowship invitation (never Group-specific). Status is computed from revoked_at/expires_at on the server clock."},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.fellowship")
    name = Column(sa.String(40), nullable=True, comment="Optional legacy internal label; omitted for unnamed invitations (ROO-221)")
    token = Column(sa.String(64), nullable=False, unique=True, comment="Shareable credential used by both the link and the QR code")
    admission_policy = Column(sa.String(16), nullable=False, comment="direct|approval")
    validity = Column(sa.String(16), nullable=False, comment="7d|30d|permanent")
    expires_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Server-authoritative expiry; null for permanent")
    revoked_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When revoked; invalidates link and QR together")
    usage_count = Column(
        sa.Integer, nullable=False, server_default=sa.text("0"), comment="Cumulative successful admissions attributed to this invitation; never decreases"
    )
    created_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Issuing End user (Owner/Admin)")
    revoked_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Revoking End user (Owner/Admin)")


class FellowshipApplication(ModelBase, AuditMixin, DeletedMixin):
    """Admission application submitted through an approval invitation."""

    __extra_table_args__ = (
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'cancelled')", name="status"),
        sa.CheckConstraint("applicant_dismissed_at IS NULL OR status = 'rejected'", name="dismissed_only_when_rejected"),
        sa.Index("uq_application_pending_user", "fellowship_id", "user_id", unique=True, postgresql_where=sa.text("status = 'pending' AND is_deleted = false")),
        {"comment": "Fellowship admission application; capacity is checked when approved, not when submitted"},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.fellowship")
    invitation_id = Column(UUID, sa.ForeignKey(FellowshipInvitation.id, ondelete="SET NULL"), nullable=True, comment="Invitation the application came through")
    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True, comment="Applicant End user (app.user.id)")
    status = Column(sa.String(16), nullable=False, server_default="pending", comment="pending|approved|rejected|cancelled")
    covenant_accepted_at = Column(sa.DateTime(timezone=True), nullable=False, comment="Explicit Covenant acceptance when applying")
    decided_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When approved, rejected, or cancelled")
    decided_by_user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Deciding Owner/Admin; null when cancelled by admission"
    )
    applicant_dismissed_at = Column(
        sa.DateTime(timezone=True), nullable=True, comment="When the applicant removed this rejected result from their own view; null while shown (ROO-324)"
    )


class FellowshipReentryRestriction(ModelBase, AuditMixin, DeletedMixin):
    """Blocks invitation-based reentry after administrative removal until an Owner/Admin lifts it."""

    __extra_table_args__ = (
        sa.Index(
            "uq_reentry_restriction_active", "fellowship_id", "user_id", unique=True, postgresql_where=sa.text("lifted_at IS NULL AND is_deleted = false")
        ),
        {"comment": "Reentry restriction created by administrative removal (ROO-129); admission refuses while lifted_at is null"},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.fellowship")
    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True, comment="Restricted End user (app.user.id)")
    restricted_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Owner/Admin who removed the person")
    lifted_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When an Owner/Admin lifted the restriction; null while active")
    lifted_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Owner/Admin who lifted the restriction")


class FellowshipCareRequest(ModelBase, AuditMixin, DeletedMixin):
    """A member's own request for care. Only the member cancels it; acknowledgement and tracking never close it."""

    __extra_table_args__ = (
        sa.CheckConstraint("status IN ('open', 'cancelled')", name="status"),
        sa.CheckConstraint("(status = 'cancelled') = (cancelled_at IS NOT NULL)", name="cancelled_at_matches_status"),
        sa.Index("uq_care_request_open_membership", "membership_id", unique=True, postgresql_where=sa.text("status = 'open' AND is_deleted = false")),
        {"comment": "Member care request (ROO-141), separate from manager tracking. No free-text content"},
    )

    membership_id = Column(
        UUID, sa.ForeignKey(FellowshipMembership.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.membership (the requester)"
    )
    status = Column(sa.String(16), nullable=False, server_default="open", comment="open|cancelled")
    cancelled_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When the member cancelled; null while open")
    acknowledged_at = Column(sa.DateTime(timezone=True), nullable=True, comment="First manager acknowledgement; does not close the request")
    acknowledged_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Acknowledging care manager (app.user.id)")


class FellowshipCareTracking(ModelBase, AuditMixin, DeletedMixin):
    """Manager-originated follow-up for one membership, independent of the member's request."""

    __extra_table_args__ = (
        sa.CheckConstraint("status IN ('pending', 'following_up', 'completed')", name="status"),
        sa.Index("uq_care_tracking_membership", "membership_id", unique=True, postgresql_where=sa.text("is_deleted = false")),
        {"comment": "Member care tracking by Owners/Admins/Group Leaders (ROO-141). No free-text pastoral notes"},
    )

    membership_id = Column(
        UUID,
        sa.ForeignKey(FellowshipMembership.id, ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="FK to fellowship.membership (the member cared for)",
    )
    status = Column(sa.String(16), nullable=False, comment="pending|following_up|completed")
    identified_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Care manager who identified the need")
    status_updated_at = Column(sa.DateTime(timezone=True), nullable=False, comment="When the status last changed")
    status_updated_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Care manager who last changed the status")


class FellowshipNotificationPreference(ModelBase, AuditMixin, DeletedMixin):
    """One member's push switches for one Fellowship (ROO-143). No row means every switch is on."""

    __extra_table_args__ = (
        sa.Index("uq_notification_preference_membership", "membership_id", unique=True, postgresql_where=sa.text("is_deleted = false")),
        {"comment": "Per-Fellowship notification preferences (ROO-143). Separate from OS permission, Devices, and the daily reminder"},
    )

    membership_id = Column(
        UUID, sa.ForeignKey(FellowshipMembership.id, ondelete="CASCADE"), nullable=False, index=True, comment="FK to fellowship.membership (whose switches)"
    )
    paused = Column(sa.Boolean, nullable=False, server_default=sa.text("false"), comment="Pause every push from this Fellowship; access is unchanged")
    announcements = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="New Announcements and One-time gatherings/activities")
    schedule_changes = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="Gathering schedule changes and cancellations")
    comments = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="Comments on my publications")
    prayers = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="Prayers for my Prayer requests")
    group_and_role_changes = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="My Group assignment and role changes")
    applications = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="New membership applications (Owners/Admins)")
    awaiting_group_leader = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="A Group left without a Group Leader (Owners/Admins)")
    care_requests = Column(sa.Boolean, nullable=False, server_default=sa.text("true"), comment="Care requests (Owners/Admins/Group Leaders)")
