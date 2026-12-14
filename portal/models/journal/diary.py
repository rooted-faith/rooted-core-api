"""Private diary ORM model (ROO-241)."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app import AppUser
from portal.models.mixins import AuditCreatedAtMixin, AuditUpdatedAtMixin


class Diary(ModelBase, AuditCreatedAtMixin, AuditUpdatedAtMixin):
    __tablename__ = "diaries"
    __extra_table_args__ = (
        sa.Index("ix_diaries_user_date_created", "user_id", sa.desc("date"), sa.desc("created_at"), sa.desc("id")),
        {"comment": "Private diary entries owned by an End user"},
    )

    user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True)
    date = Column(sa.Date, nullable=False, index=True, comment="Chosen calendar date for the diary entry")
    title = Column(sa.String(200), nullable=False)
    body = Column(sa.Text, nullable=False)
