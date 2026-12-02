"""Member reports on Fellowship publications, reviewed in the platform moderation queue (ROO-145)."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app.user import AppUser
from portal.models.auth.user import AuthUser
from portal.models.fellowship.fellowship import FellowshipMembership
from portal.models.fellowship.publication import FellowshipPublication
from portal.models.mixins import AuditMixin, DeletedMixin


class FellowshipReport(ModelBase, AuditMixin, DeletedMixin):
    """One Member's confidential report on one publication. It points at the publication and never copies or changes it."""

    __extra_table_args__ = (
        # The composite FK keeps the report in its publication's Fellowship, so a target from another Fellowship cannot be recorded.
        sa.ForeignKeyConstraint(["publication_id", "fellowship_id"], [FellowshipPublication.id, FellowshipPublication.fellowship_id], ondelete="CASCADE"),
        sa.CheckConstraint("reason IN ('spam', 'harassment', 'hate', 'sexual_content', 'violence_or_harm', 'privacy_disclosure', 'other')", name="reason"),
        sa.CheckConstraint("status IN ('open', 'dismissed', 'content_hidden')", name="status"),
        sa.CheckConstraint("(status = 'open') = (reviewed_at IS NULL)", name="reviewed_at_matches_status"),
        # One open report per reporter and publication: retries and double taps return the same report.
        sa.Index(
            "uq_report_open_publication_reporter",
            "publication_id",
            "reporter_user_id",
            unique=True,
            postgresql_where=sa.text("status = 'open' AND is_deleted = false"),
        ),
        sa.Index("ix_report_status_created_at", "status", "created_at"),
        {"comment": "Member reports on Fellowship publications for platform moderation (ROO-145); reporter identity is never shown to the author"},
    )

    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of the reported publication")
    publication_id = Column(UUID, nullable=False, index=True, comment="FK to fellowship.publication (same Fellowship)")
    reporter_user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, index=True, comment="Reporting End user; null after account deletion"
    )
    reporter_membership_id = Column(
        UUID, sa.ForeignKey(FellowshipMembership.id, ondelete="SET NULL"), nullable=True, comment="Membership the report was made under"
    )
    reason = Column(sa.String(32), nullable=False, comment="spam|harassment|hate|sexual_content|violence_or_harm|privacy_disclosure|other")
    details = Column(sa.Text, nullable=True, comment="Optional reporter context for the platform reviewer")
    status = Column(sa.String(16), nullable=False, server_default="open", comment="open|dismissed|content_hidden")
    reviewed_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When a platform Admin User reviewed it; null while open")
    reviewed_by_admin_user_id = Column(
        UUID, sa.ForeignKey(AuthUser.id, ondelete="SET NULL"), nullable=True, comment="Platform Admin User (auth.user) who reviewed it"
    )
    review_note = Column(sa.Text, nullable=True, comment="Internal reviewer note; never shown to members")
