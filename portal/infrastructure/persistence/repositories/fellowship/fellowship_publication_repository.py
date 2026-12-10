"""SQLAlchemy-backed persistence for publications, their audience Groups, Gathering arrangements, comments, prayer, and RSVPs.

The only tables read here are the publication and gathering tables, `fellowship.membership` (which
RSVPs count), and `app.user_preferences` (author display name): no journal, personal-prayer, or
Lesson-note table ever joins a Fellowship query.
"""

from datetime import date, datetime
from typing import Optional
from uuid import UUID

import sqlalchemy as sa

from portal.domain.fellowship.constants import (
    PUBLIC_PUBLICATION_KINDS,
    AudienceScope,
    CommentStatus,
    GatheringDestinationMode,
    GatheringSchedule,
    PrayerOutcome,
    PublicationKind,
    PublicationStatus,
    PublicationVisibility,
    RsvpAnswer,
)
from portal.domain.fellowship.entities import (
    Gathering,
    GatheringCoordinates,
    GatheringDestination,
    GatheringOccurrenceException,
    GatheringRuleVersion,
    Publication,
    PublicationComment,
    PublicationReader,
    RsvpCounts,
)
from portal.libs.database import Session
from portal.models.app import AppUserPreferences
from portal.models.fellowship import (
    FellowshipGatheringOccurrenceException,
    FellowshipGatheringRsvp,
    FellowshipGatheringRuleVersion,
    FellowshipMembership,
    FellowshipPublication,
    FellowshipPublicationAudienceGroup,
    FellowshipPublicationComment,
    FellowshipPublicationGathering,
    FellowshipPublicationPrayer,
)


def _destination_values(destination: Optional[GatheringDestination]) -> dict:
    coordinates = None if destination is None else destination.coordinates
    return {
        "destination_name": None if destination is None else destination.name,
        "destination_address": None if destination is None else destination.address,
        "destination_map_url": None if destination is None else destination.map_url,
        "latitude": None if coordinates is None else coordinates.latitude,
        "longitude": None if coordinates is None else coordinates.longitude,
    }


def _destination_from_row(row) -> Optional[GatheringDestination]:
    """The stored mode is whichever of map link and address is set; rows from before ROO-236 are addresses."""
    if row["destination_map_url"] is not None:
        return GatheringDestination(mode=GatheringDestinationMode.LINK, name=row["destination_name"], map_url=row["destination_map_url"])
    if row["destination_address"] is None:
        return None
    coordinates = None
    if row["latitude"] is not None:
        coordinates = GatheringCoordinates(latitude=row["latitude"], longitude=row["longitude"])
    return GatheringDestination(
        mode=GatheringDestinationMode.ADDRESS, name=row["destination_name"], address=row["destination_address"], coordinates=coordinates
    )


def _gathering_values(gathering: Gathering) -> dict:
    return {
        "schedule": gathering.schedule.value,
        "time_zone": gathering.time_zone,
        "weekday": None if gathering.weekday is None else gathering.weekday.value,
        "start_date": gathering.start_date,
        "start_time": gathering.start_time,
        "format": gathering.format.value,
        **_destination_values(gathering.destination),
        "online_url": gathering.online_url,
    }


def _gathering_from_row(row) -> Gathering:
    return Gathering(
        schedule=row["schedule"],
        time_zone=row["time_zone"],
        weekday=row["weekday"],
        start_date=row["start_date"],
        start_time=row["start_time"],
        format=row["format"],
        destination=_destination_from_row(row),
        online_url=row["online_url"],
    )


def _rule_version_values(version: GatheringRuleVersion) -> dict:
    return {
        "effective_from": version.effective_from,
        "time_zone": version.time_zone,
        "weekday": version.weekday.value,
        "start_time": version.start_time,
        "format": version.format.value,
        **_destination_values(version.destination),
        "online_url": version.online_url,
    }


def _rule_version_from_row(row) -> GatheringRuleVersion:
    return GatheringRuleVersion(
        effective_from=row["effective_from"],
        time_zone=row["time_zone"],
        weekday=row["weekday"],
        start_time=row["start_time"],
        format=row["format"],
        destination=_destination_from_row(row),
        online_url=row["online_url"],
    )


def _occurrence_exception_values(exception: GatheringOccurrenceException) -> dict:
    return {
        "original_date": exception.original_date,
        "kind": exception.kind.value,
        "start_date": exception.start_date,
        "start_time": exception.start_time,
        "format": None if exception.format is None else exception.format.value,
        **_destination_values(exception.destination),
        "online_url": exception.online_url,
    }


def _occurrence_exception_from_row(row) -> GatheringOccurrenceException:
    return GatheringOccurrenceException(
        original_date=row["original_date"],
        kind=row["kind"],
        start_date=row["start_date"],
        start_time=row["start_time"],
        format=row["format"],
        destination=_destination_from_row(row),
        online_url=row["online_url"],
    )


class FellowshipPublicationRepository:
    """Persist publications; `list_readable` is the SQL form of `can_read_publication`, `list_public` of `can_read_publicly`."""

    def __init__(self, session: Session):
        self._session = session

    def _select(self):
        audience_group_ids = (
            sa.select(sa.func.coalesce(sa.func.array_agg(FellowshipPublicationAudienceGroup.group_id), sa.text("'{}'::uuid[]")))
            .where(FellowshipPublicationAudienceGroup.publication_id == FellowshipPublication.id)
            .scalar_subquery()
        )
        prayer_count = (
            sa.select(sa.func.count())
            .select_from(FellowshipPublicationPrayer)
            .where(FellowshipPublicationPrayer.publication_id == FellowshipPublication.id)
            .scalar_subquery()
        )
        comment_count = (
            sa.select(sa.func.count())
            .select_from(FellowshipPublicationComment)
            .where(FellowshipPublicationComment.publication_id == FellowshipPublication.id)
            .where(FellowshipPublicationComment.status == CommentStatus.ACTIVE.value)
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
                FellowshipPublication.visibility,
                FellowshipPublication.status,
                FellowshipPublication.pinned_at,
                FellowshipPublication.created_at,
                FellowshipPublication.edited_at,
                FellowshipPublication.prayer_outcome,
                FellowshipPublication.answered_at,
                FellowshipPublication.answer_note,
                prayer_count.label("prayer_count"),
                comment_count.label("comment_count"),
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
                visibility=publication.visibility.value,
                status=publication.status.value,
                prayer_outcome=None if publication.prayer_outcome is None else publication.prayer_outcome.value,
                created_at=publication.created_at,
            )
            .execute()
        )
        if publication.gathering is not None:
            await (
                self._session.insert(FellowshipPublicationGathering)
                .values(publication_id=publication.id, fellowship_id=publication.fellowship_id, **_gathering_values(publication.gathering))
                .execute()
            )
        for group_id in publication.audience_group_ids:
            await (
                self._session.insert(FellowshipPublicationAudienceGroup)
                .values(publication_id=publication.id, fellowship_id=publication.fellowship_id, group_id=group_id)
                .execute()
            )

    async def _with_gatherings(self, publications: list[Publication]) -> list[Publication]:
        """Attach each Gathering's arrangement and, for One-time ones, current members' RSVP counts."""
        ids = [item.id for item in publications if item.kind == PublicationKind.GATHERING]
        if not ids:
            return publications

        def answered(answer: RsvpAnswer):
            # Only answers given under a still-active membership count: leaving ends them, and rejoining does not revive them.
            return (
                sa.select(sa.func.count())
                .select_from(FellowshipGatheringRsvp)
                .join(FellowshipMembership, sa.and_(FellowshipMembership.id == FellowshipGatheringRsvp.membership_id, FellowshipMembership.is_deleted == False))
                .where(FellowshipGatheringRsvp.publication_id == FellowshipPublicationGathering.publication_id)
                .where(FellowshipGatheringRsvp.answer == answer.value)
                .scalar_subquery()
                .label(answer.value)
            )

        rows = await (
            self._session.select(
                FellowshipPublicationGathering.publication_id,
                FellowshipPublicationGathering.schedule,
                FellowshipPublicationGathering.time_zone,
                FellowshipPublicationGathering.weekday,
                FellowshipPublicationGathering.start_date,
                FellowshipPublicationGathering.start_time,
                FellowshipPublicationGathering.format,
                FellowshipPublicationGathering.destination_name,
                FellowshipPublicationGathering.destination_address,
                FellowshipPublicationGathering.destination_map_url,
                FellowshipPublicationGathering.latitude,
                FellowshipPublicationGathering.longitude,
                FellowshipPublicationGathering.online_url,
                *(answered(answer) for answer in RsvpAnswer),
            )
            .where(FellowshipPublicationGathering.publication_id.in_(ids))
            .fetch()
        )
        by_id = {}
        for row in rows or []:
            gathering = _gathering_from_row(row)
            counts = None
            if gathering.schedule == GatheringSchedule.ONE_TIME:
                counts = RsvpCounts(**{answer.value: int(row[answer.value] or 0) for answer in RsvpAnswer})
            by_id[row["publication_id"]] = {"gathering": gathering, "rsvp_counts": counts}
        return [item.model_copy(update=by_id[item.id]) if item.id in by_id else item for item in publications]

    async def get_publication(self, *, fellowship_id: UUID, publication_id: UUID) -> Optional[Publication]:
        publication = await (
            self._select()
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.fellowship_id == fellowship_id)
            .fetchrow(as_model=Publication)
        )
        return None if publication is None else (await self._with_gatherings([publication]))[0]

    @staticmethod
    def _apply_gathering_schedule(query, gathering_schedule: Optional[GatheringSchedule]):
        if gathering_schedule is None:
            return query
        return query.where(
            sa.select(sa.literal_column("1"))
            .where(FellowshipPublicationGathering.publication_id == FellowshipPublication.id)
            .where(FellowshipPublicationGathering.schedule == gathering_schedule.value)
            .exists()
        )

    def _readable_query(
        self,
        *,
        reader: PublicationReader,
        kind: Optional[PublicationKind],
        pinned: Optional[bool],
        gathering_schedule: Optional[GatheringSchedule] = None,
        audience_scope: Optional[AudienceScope] = None,
        audience_group_id: Optional[UUID] = None,
        own: bool = False,
    ):
        if audience_group_id is not None and not reader.reads_everything and audience_group_id not in reader.group_ids and not own:
            return None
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
        if audience_scope is not None:
            query = query.where(FellowshipPublication.audience_scope == audience_scope.value)
        if audience_group_id is not None:
            query = query.where(
                sa.select(sa.literal_column("1"))
                .where(FellowshipPublicationAudienceGroup.publication_id == FellowshipPublication.id)
                .where(FellowshipPublicationAudienceGroup.group_id == audience_group_id)
                .exists()
            )
        if own:
            query = query.where(FellowshipPublication.author_membership_id == reader.membership_id)
        return self._apply_gathering_schedule(query, gathering_schedule)

    async def list_readable(
        self,
        *,
        reader: PublicationReader,
        kind: Optional[PublicationKind],
        pinned: Optional[bool],
        page: int,
        page_size: int,
        gathering_schedule: Optional[GatheringSchedule] = None,
        audience_scope: Optional[AudienceScope] = None,
        audience_group_id: Optional[UUID] = None,
        own: bool = False,
    ) -> tuple[list[Publication], int]:
        query = self._readable_query(
            reader=reader,
            kind=kind,
            pinned=pinned,
            gathering_schedule=gathering_schedule,
            audience_scope=audience_scope,
            audience_group_id=audience_group_id,
            own=own,
        )
        if query is None:
            return [], 0
        return await self._page(query, gathering_schedule=None, page=page, page_size=page_size)

    async def list_readable_gatherings(
        self,
        *,
        reader: PublicationReader,
        pinned: Optional[bool],
        gathering_schedule: Optional[GatheringSchedule] = None,
        audience_scope: Optional[AudienceScope] = None,
        audience_group_id: Optional[UUID] = None,
        own: bool = False,
    ) -> list[Publication]:
        query = self._readable_query(
            reader=reader,
            kind=PublicationKind.GATHERING,
            pinned=pinned,
            gathering_schedule=gathering_schedule,
            audience_scope=audience_scope,
            audience_group_id=audience_group_id,
            own=own,
        )
        if query is None:
            return []
        rows = await query.order_by([FellowshipPublication.created_at, FellowshipPublication.id]).fetch(as_model=Publication)
        return await self._with_gatherings(rows or [])

    async def list_public(
        self, *, fellowship_id: UUID, kind: Optional[PublicationKind], gathering_schedule: Optional[GatheringSchedule], page: int, page_size: int
    ) -> tuple[list[Publication], int]:
        """The SQL form of `can_read_publicly`: active, public, Fellowship-wide, publicly publishable kinds only."""
        query = (
            self._select()
            .where(FellowshipPublication.fellowship_id == fellowship_id)
            .where(FellowshipPublication.visibility == PublicationVisibility.PUBLIC.value)
            .where(FellowshipPublication.status == PublicationStatus.ACTIVE.value)
            .where(FellowshipPublication.audience_scope == AudienceScope.FELLOWSHIP.value)
            .where(FellowshipPublication.kind.in_([item.value for item in PUBLIC_PUBLICATION_KINDS]))
        )
        if kind is not None:
            query = query.where(FellowshipPublication.kind == kind.value)
        return await self._page(query, gathering_schedule=gathering_schedule, page=page, page_size=page_size)

    async def _page(self, query, *, gathering_schedule: Optional[GatheringSchedule], page: int, page_size: int) -> tuple[list[Publication], int]:
        """Narrow to one Gathering schedule if asked, then one page in the shared order: pinned first, then newest first."""
        query = self._apply_gathering_schedule(query, gathering_schedule)
        rows, total = await (
            query.order_by(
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
        return await self._with_gatherings(rows or []), int(total or 0)

    async def update_content(self, *, publication_id: UUID, title: Optional[str], body: str, lesson_date: Optional[date], edited_at: datetime) -> None:
        await (
            self._session.update(FellowshipPublication)
            .values(title=title, body=body, lesson_date=lesson_date, edited_at=edited_at)
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.status == PublicationStatus.ACTIVE.value)
            .execute()
        )

    async def set_status(self, *, publication_id: UUID, status: PublicationStatus, changed_at: datetime, changed_by_user_id: Optional[UUID]) -> None:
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

    async def set_prayer_outcome(self, *, publication_id: UUID, outcome: PrayerOutcome, answered_at: Optional[datetime], answer_note: Optional[str]) -> None:
        await (
            self._session.update(FellowshipPublication)
            .values(prayer_outcome=outcome.value, answered_at=answered_at, answer_note=answer_note)
            .where(FellowshipPublication.id == publication_id)
            .where(FellowshipPublication.kind == PublicationKind.PRAYER.value)
            .where(FellowshipPublication.status == PublicationStatus.ACTIVE.value)
            .execute()
        )

    # --- Gatherings --------------------------------------------------------------------------

    async def update_gathering(self, *, publication_id: UUID, gathering: Gathering) -> None:
        await (
            self._session.update(FellowshipPublicationGathering)
            .values(**_gathering_values(gathering))
            .where(FellowshipPublicationGathering.publication_id == publication_id)
            .where(FellowshipPublicationGathering.schedule == gathering.schedule.value)
            .execute()
        )

    async def list_rule_versions(self, publication_id: UUID) -> list[GatheringRuleVersion]:
        return (await self.list_rule_versions_by_publication_ids([publication_id])).get(publication_id, [])

    async def list_rule_versions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringRuleVersion]]:
        if not publication_ids:
            return {}
        rows = await (
            self._session.select(
                FellowshipGatheringRuleVersion.publication_id,
                FellowshipGatheringRuleVersion.effective_from,
                FellowshipGatheringRuleVersion.time_zone,
                FellowshipGatheringRuleVersion.weekday,
                FellowshipGatheringRuleVersion.start_time,
                FellowshipGatheringRuleVersion.format,
                FellowshipGatheringRuleVersion.destination_name,
                FellowshipGatheringRuleVersion.destination_address,
                FellowshipGatheringRuleVersion.destination_map_url,
                FellowshipGatheringRuleVersion.latitude,
                FellowshipGatheringRuleVersion.longitude,
                FellowshipGatheringRuleVersion.online_url,
            )
            .where(FellowshipGatheringRuleVersion.publication_id.in_(publication_ids))
            .order_by([FellowshipGatheringRuleVersion.publication_id, FellowshipGatheringRuleVersion.effective_from])
            .fetch()
        )
        grouped: dict[UUID, list[GatheringRuleVersion]] = {}
        for row in rows or []:
            grouped.setdefault(row["publication_id"], []).append(_rule_version_from_row(row))
        return grouped

    async def list_occurrence_exceptions(self, publication_id: UUID) -> list[GatheringOccurrenceException]:
        return (await self.list_occurrence_exceptions_by_publication_ids([publication_id])).get(publication_id, [])

    async def list_occurrence_exceptions_by_publication_ids(self, publication_ids: list[UUID]) -> dict[UUID, list[GatheringOccurrenceException]]:
        if not publication_ids:
            return {}
        rows = await (
            self._session.select(
                FellowshipGatheringOccurrenceException.publication_id,
                FellowshipGatheringOccurrenceException.original_date,
                FellowshipGatheringOccurrenceException.kind,
                FellowshipGatheringOccurrenceException.start_date,
                FellowshipGatheringOccurrenceException.start_time,
                FellowshipGatheringOccurrenceException.format,
                FellowshipGatheringOccurrenceException.destination_name,
                FellowshipGatheringOccurrenceException.destination_address,
                FellowshipGatheringOccurrenceException.destination_map_url,
                FellowshipGatheringOccurrenceException.latitude,
                FellowshipGatheringOccurrenceException.longitude,
                FellowshipGatheringOccurrenceException.online_url,
            )
            .where(FellowshipGatheringOccurrenceException.publication_id.in_(publication_ids))
            .order_by([FellowshipGatheringOccurrenceException.publication_id, FellowshipGatheringOccurrenceException.original_date])
            .fetch()
        )
        grouped: dict[UUID, list[GatheringOccurrenceException]] = {}
        for row in rows or []:
            grouped.setdefault(row["publication_id"], []).append(_occurrence_exception_from_row(row))
        return grouped

    async def insert_rule_version(self, *, publication_id: UUID, fellowship_id: UUID, version: GatheringRuleVersion) -> None:
        await (
            self._session.insert(FellowshipGatheringRuleVersion)
            .values(publication_id=publication_id, fellowship_id=fellowship_id, **_rule_version_values(version))
            .execute()
        )

    async def upsert_occurrence_exception(self, *, publication_id: UUID, fellowship_id: UUID, exception: GatheringOccurrenceException) -> None:
        values = _occurrence_exception_values(exception)
        overwritten = (
            "kind",
            "start_date",
            "start_time",
            "format",
            "destination_name",
            "destination_address",
            "destination_map_url",
            "latitude",
            "longitude",
            "online_url",
        )
        await (
            self._session.insert(FellowshipGatheringOccurrenceException)
            .values(publication_id=publication_id, fellowship_id=fellowship_id, **values)
            .on_conflict_do_update(index_elements=["publication_id", "original_date"], set_={key: values[key] for key in overwritten})
            .execute()
        )

    async def delete_occurrence_exception(self, *, publication_id: UUID, original_date: date) -> None:
        await (
            self._session.delete(FellowshipGatheringOccurrenceException)
            .where(FellowshipGatheringOccurrenceException.publication_id == publication_id)
            .where(FellowshipGatheringOccurrenceException.original_date == original_date)
            .execute()
        )

    async def set_rsvp(self, *, publication_id: UUID, user_id: UUID, membership_id: UUID, answer: RsvpAnswer, answered_at: datetime) -> None:
        await (
            self._session.insert(FellowshipGatheringRsvp)
            .values(publication_id=publication_id, user_id=user_id, membership_id=membership_id, answer=answer.value, answered_at=answered_at)
            .on_conflict_do_update(
                index_elements=["publication_id", "user_id"], set_={"membership_id": membership_id, "answer": answer.value, "answered_at": answered_at}
            )
            .execute()
        )

    async def rsvp_answers(self, *, membership_id: UUID, publication_ids: list[UUID]) -> dict[UUID, RsvpAnswer]:
        if not publication_ids:
            return {}
        rows = await (
            self._session.select(FellowshipGatheringRsvp.publication_id, FellowshipGatheringRsvp.answer)
            .where(FellowshipGatheringRsvp.membership_id == membership_id)
            .where(FellowshipGatheringRsvp.publication_id.in_(publication_ids))
            .fetch()
        )
        return {row["publication_id"]: RsvpAnswer(row["answer"]) for row in rows or []}

    # --- Prayer -----------------------------------------------------------------------------

    async def add_prayer(self, *, publication_id: UUID, user_id: UUID) -> None:
        await (
            self._session.insert(FellowshipPublicationPrayer)
            .values(publication_id=publication_id, user_id=user_id)
            .on_conflict_do_nothing(index_elements=["publication_id", "user_id"])
            .execute()
        )

    async def prayed_publication_ids(self, *, user_id: UUID, publication_ids: list[UUID]) -> set[UUID]:
        if not publication_ids:
            return set()
        rows = await (
            self._session.select(FellowshipPublicationPrayer.publication_id)
            .where(FellowshipPublicationPrayer.user_id == user_id)
            .where(FellowshipPublicationPrayer.publication_id.in_(publication_ids))
            .fetchvals()
        )
        return set(rows or [])

    # --- Comments ---------------------------------------------------------------------------

    def _select_comment(self):
        return (
            self._session.select(
                FellowshipPublicationComment.id,
                FellowshipPublicationComment.publication_id,
                FellowshipPublicationComment.fellowship_id,
                FellowshipPublicationComment.author_user_id,
                FellowshipPublicationComment.author_membership_id,
                AppUserPreferences.display_name.label("author_display_name"),
                FellowshipPublicationComment.body,
                FellowshipPublicationComment.status,
                FellowshipPublicationComment.created_at,
            )
            .select_from(FellowshipPublicationComment)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == FellowshipPublicationComment.author_user_id)
        )

    async def insert_comment(self, comment: PublicationComment) -> None:
        await (
            self._session.insert(FellowshipPublicationComment)
            .values(
                id=comment.id,
                publication_id=comment.publication_id,
                fellowship_id=comment.fellowship_id,
                author_user_id=comment.author_user_id,
                author_membership_id=comment.author_membership_id,
                body=comment.body,
                status=comment.status.value,
                created_at=comment.created_at,
            )
            .execute()
        )

    async def get_comment(self, *, fellowship_id: UUID, publication_id: UUID, comment_id: UUID) -> Optional[PublicationComment]:
        return await (
            self._select_comment()
            .where(FellowshipPublicationComment.id == comment_id)
            .where(FellowshipPublicationComment.publication_id == publication_id)
            .where(FellowshipPublicationComment.fellowship_id == fellowship_id)
            .fetchrow(as_model=PublicationComment)
        )

    async def list_comments(self, *, publication_id: UUID, page: int, page_size: int) -> tuple[list[PublicationComment], int]:
        rows, total = await (
            self._select_comment()
            .where(FellowshipPublicationComment.publication_id == publication_id)
            .where(FellowshipPublicationComment.status == CommentStatus.ACTIVE.value)
            .order_by([FellowshipPublicationComment.created_at, FellowshipPublicationComment.id])
            .limit(page_size)
            .offset(page * page_size)
            .fetchpages(no_order_by=False, as_model=PublicationComment)
        )
        return rows or [], int(total or 0)

    async def withdraw_comment(self, *, comment_id: UUID, withdrawn_at: datetime) -> None:
        await (
            self._session.update(FellowshipPublicationComment)
            .values(status=CommentStatus.WITHDRAWN.value, withdrawn_at=withdrawn_at)
            .where(FellowshipPublicationComment.id == comment_id)
            .where(FellowshipPublicationComment.status == CommentStatus.ACTIVE.value)
            .execute()
        )
