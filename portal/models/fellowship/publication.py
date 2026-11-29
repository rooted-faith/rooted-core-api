"""Publications (Posts, Shares, Announcements) and their audience Groups under the fellowship schema (ROO-131)."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app.user import AppUser
from portal.models.fellowship.fellowship import FellowshipFellowship, FellowshipGroup, FellowshipMembership
from portal.models.mixins import AuditMixin, DeletedMixin


class FellowshipPublication(ModelBase, AuditMixin, DeletedMixin):
    """One internal publication with a fixed audience. Prayer requests and Gatherings reuse this identity later."""

    __extra_table_args__ = (
        sa.CheckConstraint("kind IN ('post', 'share', 'announcement')", name="kind"),
        sa.CheckConstraint("audience_scope IN ('fellowship', 'groups')", name="audience_scope"),
        sa.CheckConstraint("status IN ('active', 'hidden', 'withdrawn')", name="status"),
        sa.CheckConstraint("kind = 'share' OR lesson_date IS NULL", name="lesson_date_share_only"),
        sa.CheckConstraint("kind = 'announcement' OR pinned_at IS NULL", name="pinned_announcement_only"),
        sa.UniqueConstraint("id", "fellowship_id"),
        sa.Index("ix_publication_fellowship_id_kind_created_at", "fellowship_id", "kind", "created_at"),
        {"comment": "Fellowship Post, Share, or Announcement; audience is fixed at publication (ADR 0017)"},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, comment="FK to fellowship.fellowship")
    kind = Column(sa.String(32), nullable=False, comment="post|share|announcement")
    author_user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, index=True, comment="Author End user (app.user.id); null after account deletion"
    )
    author_membership_id = Column(
        UUID,
        sa.ForeignKey(FellowshipMembership.id, ondelete="SET NULL"),
        nullable=True,
        comment="Membership the author wrote under; own-content rights end with it (leaving and rejoining does not restore them)",
    )
    title = Column(sa.String(120), nullable=True, comment="Optional title")
    body = Column(sa.Text, nullable=False, comment="Author's text; moderators never rewrite it")
    lesson_date = Column(sa.Date, nullable=True, comment="Shares only: Daily lesson calendar date this Share responds to")
    audience_scope = Column(sa.String(16), nullable=False, comment="fellowship|groups; groups are in publication_audience_group")
    status = Column(sa.String(16), nullable=False, server_default="active", comment="active|hidden|withdrawn")
    edited_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Last author edit")
    pinned_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Announcements only: when pinned; null when not pinned")
    pinned_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="End user who pinned it")
    status_changed_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When withdrawn or hidden")
    status_changed_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="Author who withdrew or manager who hid")


class FellowshipPublicationAudienceGroup(ModelBase, AuditMixin):
    """One Group a publication is addressed to. Composite FKs keep publication and Group in the same Fellowship."""

    __extra_table_args__ = (
        # Explicit name: the naming convention would produce 70 characters, over PostgreSQL's 63-character limit.
        sa.ForeignKeyConstraint(
            ["publication_id", "fellowship_id"],
            [FellowshipPublication.id, FellowshipPublication.fellowship_id],
            ondelete="CASCADE",
            name="fk_publication_audience_group_publication_id_fellowship_id",
        ),
        # Groups are archived, never deleted alone; CASCADE only lets a purged Fellowship take its rows with it.
        sa.ForeignKeyConstraint(["group_id", "fellowship_id"], [FellowshipGroup.id, FellowshipGroup.fellowship_id], ondelete="CASCADE"),
        sa.UniqueConstraint("publication_id", "group_id"),
        {"comment": "Audience Groups of a Group-scoped publication; never rewritten after publication"},
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (same Fellowship)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of both the publication and the Group")
    group_id = Column(UUID, nullable=False, index=True, comment="FK to fellowship.group (same Fellowship)")
