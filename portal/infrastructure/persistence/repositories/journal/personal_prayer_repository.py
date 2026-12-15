"""PostgreSQL persistence for Personal prayers and their dated history (ROO-245, ROO-246).

Events have no owner column: every event read or write is scoped through its prayer's `user_id`.
"""

from datetime import date
from typing import Any
from uuid import UUID, uuid7

import sqlalchemy as sa

from portal.domain.journal.constants import PersonalPrayerFilter, PersonalPrayerStatus, PrayerEventKind, PrayerProgressKind
from portal.domain.journal.entities import PersonalPrayer, PersonalPrayerSummary, PrayerEvent, PrayerProgress
from portal.libs.database import Session
from portal.libs.database.execute_result import affected_rows
from portal.models.journal import PersonalPrayer as PersonalPrayerRow
from portal.models.journal import PersonalPrayerEvent as PrayerEventRow

_PRAYER_COLUMNS = (
    PersonalPrayerRow.id,
    PersonalPrayerRow.user_id,
    PersonalPrayerRow.date,
    PersonalPrayerRow.title,
    PersonalPrayerRow.body,
    PersonalPrayerRow.status,
    PersonalPrayerRow.archived_at,
    PersonalPrayerRow.created_at,
    PersonalPrayerRow.updated_at,
)
_EVENT_COLUMNS = (
    PrayerEventRow.id,
    PrayerEventRow.prayer_id,
    PrayerEventRow.kind,
    PrayerEventRow.date,
    PrayerEventRow.body,
    PrayerEventRow.from_status,
    PrayerEventRow.to_status,
    PrayerEventRow.created_at,
    PrayerEventRow.updated_at,
)
_PROGRESS_EVENT_KINDS = tuple(kind.value for kind in PrayerProgressKind if kind != PrayerProgressKind.CREATED)
# Write order, not local `date`: a timezone change between two followups must not reorder them.
_EVENT_ORDER = (PrayerEventRow.created_at.desc(), PrayerEventRow.id.desc())
# now() is the transaction start, taken before waiting for the prayer lock; history must follow the order the writes won it.
_WRITE_TIME = sa.func.statement_timestamp()


def _filter_clause(prayer_filter: PersonalPrayerFilter) -> sa.ColumnElement[bool]:
    if prayer_filter == PersonalPrayerFilter.ARCHIVED:
        return PersonalPrayerRow.archived_at.is_not(None)
    if prayer_filter == PersonalPrayerFilter.ALL:
        return PersonalPrayerRow.archived_at.is_(None)
    return sa.and_(PersonalPrayerRow.archived_at.is_(None), PersonalPrayerRow.status == PersonalPrayerStatus(prayer_filter.value).value)


def _owned_prayer_id_subquery(user_id: UUID, prayer_id: UUID) -> sa.Select:
    return sa.select(PersonalPrayerRow.id).where(PersonalPrayerRow.id == prayer_id, PersonalPrayerRow.user_id == user_id)


def _owned_followup_clause(user_id: UUID, prayer_id: UUID, followup_id: UUID) -> sa.ColumnElement[bool]:
    return sa.and_(
        PrayerEventRow.id == followup_id,
        PrayerEventRow.kind == PrayerEventKind.FOLLOWUP.value,
        PrayerEventRow.prayer_id.in_(_owned_prayer_id_subquery(user_id, prayer_id)),
    )


class PersonalPrayerRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    async def _get_event(self, event_id: UUID) -> PrayerEvent | None:
        return await self._session.select(*_EVENT_COLUMNS).where(PrayerEventRow.id == event_id).fetchrow(as_model=PrayerEvent)

    async def _insert_event(
        self,
        *,
        prayer_id: UUID,
        kind: PrayerEventKind,
        event_date: date,
        body: str | None = None,
        from_status: PersonalPrayerStatus | None = None,
        to_status: PersonalPrayerStatus | None = None,
    ) -> UUID:
        event_id = uuid7()
        await (
            self._session.insert(PrayerEventRow)
            .values(
                id=event_id,
                prayer_id=prayer_id,
                kind=kind.value,
                date=event_date,
                body=body,
                from_status=from_status.value if from_status is not None else None,
                to_status=to_status.value if to_status is not None else None,
                created_at=_WRITE_TIME,
                updated_at=_WRITE_TIME,
            )
            .execute()
        )
        return event_id

    async def create(self, *, user_id: UUID, prayer_date: date, title: str, body: str) -> PersonalPrayer:
        prayer_id = uuid7()
        await (
            self._session.insert(PersonalPrayerRow)
            .values(id=prayer_id, user_id=user_id, date=prayer_date, title=title, body=body, status=PersonalPrayerStatus.ONGOING.value)
            .execute()
        )
        saved = await self.get_for_user(user_id=user_id, prayer_id=prayer_id)
        if saved is None:
            raise RuntimeError(f"Inserted personal prayer id={prayer_id} for user={user_id} could not be read back")
        return saved

    async def get_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        return await (
            self._session.select(*_PRAYER_COLUMNS)
            .where(PersonalPrayerRow.id == prayer_id)
            .where(PersonalPrayerRow.user_id == user_id)
            .fetchrow(as_model=PersonalPrayer)
        )

    async def lock_for_user(self, *, user_id: UUID, prayer_id: UUID) -> PersonalPrayer | None:
        # Session fetch helpers run outside a transaction, where FOR UPDATE is released at once.
        # execute() opens the request transaction first, so the lock is held until commit/rollback.
        await self._session.execute(_owned_prayer_id_subquery(user_id, prayer_id).with_for_update())
        return await self.get_for_user(user_id=user_id, prayer_id=prayer_id)

    async def list_for_user(self, *, user_id: UUID, prayer_filter: PersonalPrayerFilter, page: int, page_size: int) -> tuple[list[PersonalPrayerSummary], int]:
        activity = (
            sa.select(
                PrayerEventRow.prayer_id.label("prayer_id"),
                sa.func.max(PrayerEventRow.created_at).label("last_event_at"),
                sa.func.count(PrayerEventRow.id).filter(PrayerEventRow.kind == PrayerEventKind.FOLLOWUP.value).label("followup_count"),
            )
            .group_by(PrayerEventRow.prayer_id)
            .subquery("prayer_activity")
        )
        # GREATEST skips NULL, so a prayer with no events falls back to its own creation time.
        last_activity_at = sa.func.greatest(PersonalPrayerRow.created_at, activity.c.last_event_at)
        summaries, total = await (
            self._session.select(
                *_PRAYER_COLUMNS, last_activity_at.label("last_activity_at"), sa.func.coalesce(activity.c.followup_count, 0).label("followup_count")
            )
            .outerjoin(activity, activity.c.prayer_id == PersonalPrayerRow.id)
            .where(PersonalPrayerRow.user_id == user_id)
            .where(_filter_clause(prayer_filter))
            .order_by(last_activity_at.desc(), PersonalPrayerRow.created_at.desc(), PersonalPrayerRow.id.desc())
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(no_order_by=False, as_model=PersonalPrayerSummary)
        )
        summaries = summaries or []
        if summaries:
            latest_events = await (
                self._session.select(*_EVENT_COLUMNS)
                .distinct(PrayerEventRow.prayer_id)
                .where(PrayerEventRow.prayer_id.in_([summary.id for summary in summaries]))
                .order_by(PrayerEventRow.prayer_id, *_EVENT_ORDER)
                .fetch(as_model=PrayerEvent)
            )
            latest_by_prayer = {event.prayer_id: event for event in latest_events or []}
            summaries = [summary.model_copy(update={"latest_event": latest_by_prayer.get(summary.id)}) for summary in summaries]
        return summaries, int(total or 0)

    async def list_events_for_user(self, *, user_id: UUID, prayer_id: UUID) -> list[PrayerEvent]:
        events = await (
            self._session.select(*_EVENT_COLUMNS)
            .where(PrayerEventRow.prayer_id.in_(_owned_prayer_id_subquery(user_id, prayer_id)))
            .order_by(*_EVENT_ORDER)
            .fetch(as_model=PrayerEvent)
        )
        return events or []

    async def list_progress_for_user(self, *, user_id: UUID, from_date: date, to_date: date) -> list[PrayerProgress]:
        text = sa.Text()
        created = (
            sa.select(
                sa.literal(PrayerProgressKind.CREATED.value, text).label("kind"),
                PersonalPrayerRow.id.label("id"),
                PersonalPrayerRow.date.label("date"),
                PersonalPrayerRow.id.label("prayer_id"),
                PersonalPrayerRow.title.label("prayer_title"),
                PersonalPrayerRow.body.label("body"),
                sa.cast(sa.null(), text).label("from_status"),
                sa.cast(sa.null(), text).label("to_status"),
                PersonalPrayerRow.created_at.label("created_at"),
                # The prayer's own updated_at moves with status and archive changes; the original is never edited.
                PersonalPrayerRow.created_at.label("updated_at"),
            )
            .where(PersonalPrayerRow.user_id == user_id)
            .where(PersonalPrayerRow.date.between(from_date, to_date))
        )
        events = (
            sa.select(
                PrayerEventRow.kind,
                PrayerEventRow.id,
                PrayerEventRow.date,
                PrayerEventRow.prayer_id,
                PersonalPrayerRow.title,
                PrayerEventRow.body,
                PrayerEventRow.from_status,
                PrayerEventRow.to_status,
                PrayerEventRow.created_at,
                PrayerEventRow.updated_at,
            )
            .join(PersonalPrayerRow, PersonalPrayerRow.id == PrayerEventRow.prayer_id)
            .where(PersonalPrayerRow.user_id == user_id)
            .where(PrayerEventRow.kind.in_(_PROGRESS_EVENT_KINDS))
            .where(PrayerEventRow.date.between(from_date, to_date))
        )
        progress = sa.union_all(created, events).subquery("prayer_progress")
        items = await (
            self._session.select(*progress.c).select_from(progress).order_by(progress.c.created_at.desc(), progress.c.id.desc()).fetch(as_model=PrayerProgress)
        )
        return items or []

    async def add_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date, body: str) -> PrayerEvent | None:
        if await self.get_for_user(user_id=user_id, prayer_id=prayer_id) is None:
            return None
        event_id = await self._insert_event(prayer_id=prayer_id, kind=PrayerEventKind.FOLLOWUP, event_date=event_date, body=body)
        saved = await self._get_event(event_id)
        if saved is None:
            raise RuntimeError(f"Inserted prayer followup id={event_id} for prayer={prayer_id} could not be read back")
        return saved

    async def update_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID, body: str) -> PrayerEvent | None:
        result = await (
            self._session.update(PrayerEventRow)
            .values(body=body, updated_at=_WRITE_TIME)
            .where(_owned_followup_clause(user_id, prayer_id, followup_id))
            .execute()
        )
        if affected_rows(result) < 1:
            return None
        return await self._get_event(followup_id)

    async def delete_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID) -> bool:
        result = await self._session.delete(PrayerEventRow).where(_owned_followup_clause(user_id, prayer_id, followup_id)).execute()
        return affected_rows(result) > 0

    async def _update_with_event(
        self, *, user_id: UUID, prayer_id: UUID, guard: sa.ColumnElement[bool], values: dict[str, Any], event: dict[str, Any]
    ) -> PersonalPrayer | None:
        """Update the owned prayer while `guard` holds and record `event`; None, with nothing written, when no row matched."""
        result = await (
            self._session.update(PersonalPrayerRow)
            .values(**values, updated_at=_WRITE_TIME)
            .where(PersonalPrayerRow.id == prayer_id)
            .where(PersonalPrayerRow.user_id == user_id)
            .where(guard)
            .execute()
        )
        if affected_rows(result) < 1:
            return None
        await self._insert_event(prayer_id=prayer_id, **event)
        return await self.get_for_user(user_id=user_id, prayer_id=prayer_id)

    async def change_status_for_user(
        self, *, user_id: UUID, prayer_id: UUID, from_status: PersonalPrayerStatus, to_status: PersonalPrayerStatus, event_date: date, body: str | None
    ) -> PersonalPrayer | None:
        return await self._update_with_event(
            user_id=user_id,
            prayer_id=prayer_id,
            guard=sa.and_(PersonalPrayerRow.archived_at.is_(None), PersonalPrayerRow.status == from_status.value),
            values={"status": to_status.value},
            event={"kind": PrayerEventKind.STATUS_CHANGE, "event_date": event_date, "body": body, "from_status": from_status, "to_status": to_status},
        )

    async def archive_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        return await self._update_with_event(
            user_id=user_id,
            prayer_id=prayer_id,
            guard=PersonalPrayerRow.archived_at.is_(None),
            values={"archived_at": _WRITE_TIME},
            event={"kind": PrayerEventKind.ARCHIVE, "event_date": event_date},
        )

    async def restore_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date) -> PersonalPrayer | None:
        return await self._update_with_event(
            user_id=user_id,
            prayer_id=prayer_id,
            guard=PersonalPrayerRow.archived_at.is_not(None),
            values={"archived_at": None},
            event={"kind": PrayerEventKind.RESTORE, "event_date": event_date},
        )

    async def delete_for_user(self, *, user_id: UUID, prayer_id: UUID) -> bool:
        # History goes with the prayer through the event foreign key's ON DELETE CASCADE.
        result = await self._session.delete(PersonalPrayerRow).where(PersonalPrayerRow.id == prayer_id).where(PersonalPrayerRow.user_id == user_id).execute()
        return affected_rows(result) > 0
