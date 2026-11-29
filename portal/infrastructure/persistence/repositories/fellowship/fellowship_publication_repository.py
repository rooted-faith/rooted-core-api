"""SQLAlchemy-backed persistence for Posts, Shares, and Announcements and their audience Groups.

The only tables read here are the publication tables and `app.user_preferences` (author display
name): no journal, personal-prayer, or Lesson-note table ever joins a Fellowship query.
"""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

import sqlalchemy as sa

from portal.domain.fellowship.constants import AudienceScope, PublicationKind, PublicationStatus
from portal.domain.fellowship.entities import Publication, PublicationReader
from portal.libs.database import Session
from portal.models.app import AppUserPreferences
from portal.models.fellowship import FellowshipPublication, FellowshipPublicationAudienceGroup


class FellowshipPublicationRepository:
    """Persist publications; `list_readable` is the SQL form of `can_read_publication`."""

    def __init__(self, session: Session):
        self._session = session

    def _select(self):
        audience_group_ids = (
            sa.select(sa.func.coalesce(sa.func.array_agg(FellowshipPublicationAudienceGroup.group_id), sa.text("'{}'::uuid[]")))
            .where(FellowshipPublicationAudienceGroup.publication_id == FellowshipPublication.id)
            .scalar_subquery()
        )
        return (
            self._session.select(
                FellowshipPublication.id,
                FellowshipPublication.fellowship_id,
                FellowshipPublication.kind,
                FellowshipPublication.author_user_id,
                FellowshipPublication.author_membership_id,
                AppUserPreferences.display_name.label("author_display_name"),
                FellowshipPublication.title,
                FellowshipPublication.body,
                FellowshipPublication.lesson_date,
                FellowshipPublication.audience_scope,
                audience_group_ids.label("audience_group_ids"),
                FellowshipPublication.status,
                FellowshipPublication.pinned_at,
                FellowshipPublication.created_at,
                FellowshipPublication.edited_at,
            )
            .select_from(FellowshipPublication)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipPublication.author_user_id)
            .where(FellowshipPublication.is_deleted == False)
        )

    async def insert_publication(self, publication: Publication) -> None:
        await (
            self._session.insert(FellowshipPublication)
            .values(
                id=publication.id,
                fellowship_id=publication.fellowship_id,
                kind=publication.kind.value,
                author_user_id=publication.author_user_id,
                author_membership_id=publication.author_membership_id,
                title=publication.title,
                body=publication.body,
                lesson_date=publication.lesson_date,
                audience_scope=publication.audience_scope.value,
                status=publication.status.value,
                created_at=publication.created_at,
            )
            .execute()
        )
        for group_id in publication.audience_group_ids:
            await (
                self._session.insert(FellowshipPublicationAudienceGroup)
                .values(publication_id=publication.id, fellowship_id=publication.fellowship_id, group_id=group_id)
                .execute()
            )

    async def get_publication(self, *, fellowship_id: UUID, publication_id: UUID) -> Optional[Publication]:
        return await (
            self._select()
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.fellowship_id == fellowship_id)
            .fetchrow(as_model=Publication)
        )

    async def list_readable(
        self, *, reader: PublicationReader, kind: Optional[PublicationKind], pinned: Optional[bool], page: int, page_size: int
    ) -> tuple[list[Publication], int]:
        query = (
            self._select()
            .where(FellowshipPublication.fellowship_id == reader.fellowship_id)
            .where(FellowshipPublication.status != PublicationStatus.WITHDRAWN.value)
        )
        if not reader.reads_everything:
            audience = FellowshipPublication.audience_scope == AudienceScope.FELLOWSHIP.value
            if reader.group_ids:
                in_reader_group = (
                    sa.select(sa.literal_column("1"))
                    .where(FellowshipPublicationAudienceGroup.publication_id == FellowshipPublication.id)
                    .where(FellowshipPublicationAudienceGroup.group_id.in_(reader.group_ids))
                    .exists()
                )
                audience = sa.or_(audience, in_reader_group)
            query = query.where(
                sa.or_(
                    FellowshipPublication.author_membership_id == reader.membership_id,
                    sa.and_(FellowshipPublication.status == PublicationStatus.ACTIVE.value, audience),
                )
            )
        if kind is not None:
            query = query.where(FellowshipPublication.kind == kind.value)
        if pinned is not None:
            query = query.where(FellowshipPublication.pinned_at.isnot(None) if pinned else FellowshipPublication.pinned_at.is_(None))
        rows, total = await (
            query.order_by(
                # A list: this builder's order_by takes one clause (or a list), not several arguments.
                [
                    FellowshipPublication.pinned_at.is_(None),
                    FellowshipPublication.pinned_at.desc(),
                    FellowshipPublication.created_at.desc(),
                    FellowshipPublication.id.desc(),
                ]
            )
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(no_order_by=False, as_model=Publication)
        )
        return rows or [], int(total or 0)

    async def update_content(self, *, publication_id: UUID, title: Optional[str], body: str, lesson_date: Optional[date], edited_at: datetime) -> None:
        await (
            self._session.update(FellowshipPublication)
            .values(title=title, body=body, lesson_date=lesson_date, edited_at=edited_at)
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.status == PublicationStatus.ACTIVE.value)
            .execute()
        )

    async def set_status(self, *, publication_id: UUID, status: PublicationStatus, changed_at: datetime, changed_by_user_id: UUID) -> None:
        await (
            self._session.update(FellowshipPublication)
            .values(status=status.value, status_changed_at=changed_at, status_changed_by_user_id=changed_by_user_id, pinned_at=None, pinned_by_user_id=None)
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.status != PublicationStatus.WITHDRAWN.value)
            .execute()
        )

    async def set_pinned(self, *, publication_id: UUID, pinned_at: Optional[datetime], pinned_by_user_id: Optional[UUID]) -> None:
        await (
            self._session.update(FellowshipPublication)
            .values(pinned_at=pinned_at, pinned_by_user_id=pinned_by_user_id)
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.status == PublicationStatus.ACTIVE.value)
            .execute()
        )
