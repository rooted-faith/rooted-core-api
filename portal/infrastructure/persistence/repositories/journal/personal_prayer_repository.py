"""PostgreSQL persistence for Personal prayers and their dated history (ROO-245).

Events have no owner column: every event read or write is scoped through its prayer's `user_id`.
"""

from datetime import date
from uuid import UUID, uuid7

import sqlalchemy as sa

from portal.domain.journal.constants import PersonalPrayerStatus, PrayerEventKind
from portal.domain.journal.entities import PersonalPrayer, PersonalPrayerSummary, PrayerEvent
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
    PersonalPrayerRow.created_at,
    PersonalPrayerRow.updated_at,
)
_EVENT_COLUMNS = (
    PrayerEventRow.id,
    PrayerEventRow.prayer_id,
    PrayerEventRow.kind,
    PrayerEventRow.date,
    PrayerEventRow.body,
    PrayerEventRow.created_at,
    PrayerEventRow.updated_at,
)
# Write order, not local `date`: a timezone change between two followups must not reorder them.
_EVENT_ORDER = (PrayerEventRow.created_at.desc(), PrayerEventRow.id.desc())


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

    async def list_for_user(self, *, user_id: UUID, page: int, page_size: int) -> tuple[list[PersonalPrayerSummary], int]:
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

    async def add_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, event_date: date, body: str) -> PrayerEvent | None:
        if await self.get_for_user(user_id=user_id, prayer_id=prayer_id) is None:
            return None
        event_id = uuid7()
        await (
            self._session.insert(PrayerEventRow)
            .values(id=event_id, prayer_id=prayer_id, kind=PrayerEventKind.FOLLOWUP.value, date=event_date, body=body)
            .execute()
        )
        saved = await self._get_event(event_id)
        if saved is None:
            raise RuntimeError(f"Inserted prayer followup id={event_id} for prayer={prayer_id} could not be read back")
        return saved

    async def update_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID, body: str) -> PrayerEvent | None:
        result = await (
            self._session.update(PrayerEventRow)
            .values(body=body, updated_at=sa.func.now())
            .where(_owned_followup_clause(user_id, prayer_id, followup_id))
            .execute()
        )
        if affected_rows(result) < 1:
            return None
        return await self._get_event(followup_id)

    async def delete_followup_for_user(self, *, user_id: UUID, prayer_id: UUID, followup_id: UUID) -> bool:
        result = await self._session.delete(PrayerEventRow).where(_owned_followup_clause(user_id, prayer_id, followup_id)).execute()
        return affected_rows(result) > 0
