"""App feedback submissions (ROO-374)."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.mixins import AuditCreatedAtMixin, AuditUpdatedAtMixin


class AppFeedback(ModelBase, AuditCreatedAtMixin, AuditUpdatedAtMixin):
    """
    One submission from a guest or an End user, kept indefinitely.

    user_id and updated_by are snapshots without foreign keys: the row outlives the account and the editor.
    Images are content.file rows linked by content.file_association (resource_name 'feedback').
    """

    __extra_table_args__ = (
        sa.CheckConstraint("category IN ('problem', 'suggestion', 'content_error', 'other')", name="category"),
        sa.CheckConstraint("status IN ('new', 'in_progress', 'resolved', 'closed')", name="status"),
        sa.CheckConstraint("platform IN ('ios', 'android')", name="platform"),
        {"comment": "App feedback for the support queue (ROO-374); retained indefinitely"},
    )

    category = Column(sa.String(16), nullable=False, comment="problem|suggestion|content_error|other")
    content = Column(sa.Text, nullable=False, comment="Submitted text, 1-2000 characters")
    email = Column(sa.String(320), nullable=True, comment="Contact email as submitted; never filled in from the account")
    user_id = Column(UUID, nullable=True, comment="Snapshot of app.user.id, no FK; null for guests")
    user_name = Column(sa.String(100), nullable=True, comment="Snapshot of the display name; null for guests")
    app_version = Column(sa.String(32), nullable=False, comment="Installed App version")
    build_number = Column(sa.String(32), nullable=False, comment="Installed App build")
    platform = Column(sa.String(16), nullable=False, comment="ios|android")
    os_version = Column(sa.String(64), nullable=False, comment="Operating system version")
    device_model = Column(sa.String(128), nullable=False, comment="Device model")
    locale = Column(sa.String(35), nullable=False, comment="App locale, BCP 47")
    status = Column(sa.String(16), nullable=False, server_default="new", comment="new|in_progress|resolved|closed")
    internal_note = Column(sa.Text, nullable=True, comment="Current staff note; never shown to the sender")
    updated_by = Column(UUID, nullable=True, comment="Snapshot of the last Admin User (auth.user.id) who edited it, no FK; null until edited")
