"""Private Bookmarks and Verse highlights ORM model (ROO-258)."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app import AppUser
from portal.models.bible.catalog import BibleVerse
from portal.models.mixins import AuditCreatedAtMixin, AuditUpdatedAtMixin


class BibleVerseMark(ModelBase, AuditCreatedAtMixin, AuditUpdatedAtMixin):
    """
    One row per End user, verse, and kind, active or removed.

    A verse belongs to one book of one version, so verse_id also identifies the Bible version.
    """

    __tablename__ = "verse_marks"
    __extra_table_args__ = (
        sa.UniqueConstraint("user_id", "verse_id", "kind"),
        sa.UniqueConstraint("receipt_id"),
        sa.CheckConstraint("kind IN ('bookmark', 'highlight')", name="kind"),
        sa.CheckConstraint("color IN ('yellow', 'green', 'blue', 'purple')", name="color"),
        sa.CheckConstraint("(kind = 'highlight') = (color IS NOT NULL)", name="highlight_color"),
        sa.CheckConstraint("removed_at IS NULL OR receipt_id IS NOT NULL", name="removal_receipt"),
        sa.Index(
            "ix_verse_marks_active_owner_kind_added", "user_id", "kind", sa.desc("created_at"), sa.desc("id"), postgresql_where=sa.text("removed_at IS NULL")
        ),
        {"comment": "Private Bookmarks and Verse highlights owned by an End user"},
    )

    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False)
    verse_id = Column(
        UUID,
        sa.ForeignKey(BibleVerse.id, ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Marked verse (which also identifies the version); RESTRICT so catalog deletion cannot silently erase marks",
    )
    kind = Column(sa.String(16), nullable=False)
    color = Column(sa.String(16), nullable=True, comment="Highlight color token; highlights only")
    removed_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Set while removed; null while active")
    receipt_id = Column(UUID, nullable=True, comment="Restoration receipt of the latest removal; kept after a restore to recognize a repeat")
