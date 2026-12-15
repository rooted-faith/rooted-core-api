"""Personal prayer ORM models (ROO-245, ROO-246): the original matter, its status and archive state, and its dated history."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app import AppUser
from portal.models.mixins import AuditCreatedAtMixin, AuditUpdatedAtMixin


class PersonalPrayer(ModelBase, AuditCreatedAtMixin, AuditUpdatedAtMixin):
    __tablename__ = "personal_prayers"
    __extra_table_args__ = (
        sa.CheckConstraint("status IN ('ongoing', 'answered', 'released')", name="status"),
        {"comment": "Private prayer matters owned by an End user; title and body are the original writing"},
    )

    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True)
    date = Column(sa.Date, nullable=False, comment="Author's local calendar date when the prayer was started")
    title = Column(sa.String(200), nullable=False)
    body = Column(sa.Text, nullable=False)
    status = Column(sa.String(16), nullable=False, server_default=sa.text("'ongoing'"))
    archived_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Set while archived (read-only); separate from status")


class PersonalPrayerEvent(ModelBase, AuditCreatedAtMixin, AuditUpdatedAtMixin):
    __tablename__ = "personal_prayer_events"
    __extra_table_args__ = (
        sa.CheckConstraint("kind IN ('followup', 'status_change', 'archive', 'restore')", name="kind"),
        sa.CheckConstraint("kind <> 'followup' OR body IS NOT NULL", name="followup_body"),
        sa.CheckConstraint("from_status IN ('ongoing', 'answered', 'released')", name="from_status"),
        sa.CheckConstraint("to_status IN ('ongoing', 'answered', 'released')", name="to_status"),
        sa.CheckConstraint(
            "CASE WHEN kind = 'status_change' THEN from_status IS NOT NULL AND to_status IS NOT NULL AND from_status <> to_status"
            " ELSE from_status IS NULL AND to_status IS NULL END",
            name="transition",
        ),
        sa.Index("ix_personal_prayer_events_prayer_created", "prayer_id", sa.desc("created_at"), sa.desc("id")),
        {"comment": "Dated history of a Personal prayer"},
    )

    prayer_id = Column(UUID, sa.ForeignKey(PersonalPrayer.id, ondelete="CASCADE"), nullable=False)
    kind = Column(sa.String(32), nullable=False)
    date = Column(sa.Date, nullable=False, comment="Author's local calendar date when the event was written")
    body = Column(sa.Text, nullable=True, comment="Followup text, or the optional explanation of a status change")
    from_status = Column(sa.String(16), nullable=True, comment="status_change only")
    to_status = Column(sa.String(16), nullable=True, comment="status_change only")
