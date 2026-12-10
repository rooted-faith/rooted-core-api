"""Publish, read, edit, withdraw, hide, and pin publications; pray, mark outcomes, comment, and RSVP (ADR 0017, ROO-131, ROO-133, ROO-135).

Public reads (ROO-139) need no End user at all: they return a reduced copy of active public publications
and never open a response or change path, which all still require a current membership.

Rules live in `portal.domain.fellowship.publication_policies`; this service loads the caller's current
membership and the Fellowship's Groups, applies them, and picks the error a client can act on.
Mutations lock the Fellowship row first, the lock Group transfer and archive take, so a publication can
never land in a Group that is being archived or be edited by an author who is being moved out.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Callable, Optional, Sequence
from uuid import UUID, uuid4

from portal.application.fellowship.commands import (
    AddCommentCommand,
    CommentListQuery,
    EditPublicationCommand,
    GatheringCommand,
    GatheringDestinationCommand,
    OccurrenceChangeCommand,
    OccurrenceListQuery,
    PublicationListQuery,
    PublicPublicationListQuery,
    PublishCommand,
    RsvpCommand,
    RuleChangeCommand,
    UpdatePrayerOutcomeCommand,
)
from portal.application.fellowship.results import (
    AudienceGroupOptionResult,
    AudienceGroupResult,
    AudienceOptionsResult,
    AudienceResult,
    CommentPageResult,
    CommentResult,
    CommentViewerResult,
    EffectiveOccurrenceResult,
    GatheringChangePreviewResult,
    GatheringCoordinatesResult,
    GatheringDestinationResult,
    GatheringNextStartResult,
    GatheringOnlineResult,
    GatheringResult,
    GatheringRuleResult,
    OccurrenceListResult,
    PrayerResult,
    PublicationAuthorResult,
    PublicationPageResult,
    PublicationResult,
    PublicationViewerResult,
    PublicAuthorResult,
    PublicFellowshipResult,
    PublicPublicationPageResult,
    PublicPublicationResult,
    RsvpCountsResult,
    RsvpResult,
)
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import (
    GATHERING_OCCURRENCE_PREVIEW_WEEKS_DEFAULT,
    GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX,
    OCCURRENCE_PAGE_LIMIT_MAX,
    OCCURRENCE_PAGE_LIMIT_MIN,
    PUBLIC_PUBLICATION_KINDS,
    AudienceScope,
    CommentStatus,
    FellowshipErrorCode,
    GatheringDestinationMode,
    GatheringSchedule,
    GroupStatus,
    OccurrenceChangeAction,
    PrayerOutcome,
    PublicationKind,
    PublicationOrder,
    PublicationStatus,
    PublicationVisibility,
    RsvpAnswer,
)
from portal.domain.fellowship.entities import (
    EffectiveOccurrence,
    Fellowship,
    FellowshipGroup,
    FellowshipMember,
    Gathering,
    GatheringCoordinates,
    GatheringDestination,
    GatheringNextStart,
    GatheringOccurrenceException,
    GatheringRule,
    GatheringRuleVersion,
    Publication,
    PublicationComment,
    RsvpCounts,
)
from portal.domain.fellowship.gathering_occurrences import (
    build_cancelled_exception,
    build_override_exception,
    build_rule_version,
    conflicting_future_rule,
    expand_occurrences,
    local_today,
    next_gathering_start,
    occurrence_matches_rule,
    page_forward_occurrences,
    rule_for_date,
    rules_from_today,
)
from portal.domain.fellowship.gatherings import GatheringRuleError, build_gathering, parse_destination_mode
from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.fellowship.policies import can_interact_in_group
from portal.domain.fellowship.ports import (
    FellowshipGroupRepositoryPort,
    FellowshipNotificationPublisherPort,
    FellowshipRepositoryPort,
    NullFellowshipNotificationPublisher,
    PublicationRepositoryPort,
)
from portal.domain.fellowship.publication_policies import (
    can_comment,
    can_edit_publication,
    can_hide_publication,
    can_pin_publication,
    can_pray,
    can_read_publication,
    can_read_publicly,
    can_read_responses,
    can_report_publication,
    can_rsvp,
    can_update_prayer_outcome,
    can_withdraw_comment,
    can_withdraw_publication,
    is_author,
    is_comment_author,
    is_publicly_publishable,
    may_publish,
    may_publish_publicly,
    publication_reader,
)
from portal.exceptions.responses import BadRequestException, ConflictErrorException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


def _destination_result(destination: Optional[GatheringDestination]) -> Optional[GatheringDestinationResult]:
    if destination is None:
        return None
    coordinates = destination.coordinates
    return GatheringDestinationResult(
        mode=destination.mode,
        name=destination.name,
        address=destination.address,
        map_url=destination.map_url,
        coordinates=None if coordinates is None else GatheringCoordinatesResult(latitude=coordinates.latitude, longitude=coordinates.longitude),
    )


def _rule_result(rule: GatheringRule) -> GatheringRuleResult:
    return GatheringRuleResult(
        effective_from=rule.effective_from,
        time_zone=rule.time_zone,
        weekday=rule.weekday,
        start_time=rule.start_time,
        format=rule.format,
        destination=_destination_result(rule.destination),
        online=None if rule.online_url is None else GatheringOnlineResult(url=rule.online_url),
    )


def gathering_to_result(
    gathering: Optional[Gathering], *, next_start: Optional[GatheringNextStart] = None, rules: Optional[Sequence[GatheringRule]] = None
) -> Optional[GatheringResult]:
    """The arrangement as members read it, join link included; public reads drop the link."""
    if gathering is None:
        return None
    next_start_result = None
    if next_start is not None:
        next_start_result = GatheringNextStartResult(
            start_date=next_start.start_date, start_time=next_start.start_time, time_zone=next_start.time_zone, starts_at=next_start.starts_at
        )
    return GatheringResult(
        schedule=gathering.schedule,
        time_zone=gathering.time_zone,
        weekday=gathering.weekday,
        start_date=gathering.start_date,
        start_time=gathering.start_time,
        starts_at=gathering.starts_at(),
        next_start=next_start_result,
        format=gathering.format,
        destination=_destination_result(gathering.destination),
        online=None if gathering.online_url is None else GatheringOnlineResult(url=gathering.online_url),
        rules=None if rules is None else [_rule_result(rule) for rule in rules],
    )


class FellowshipPublicationService:
    """Internal publications with explicit Fellowship, single-Group, or multi-Group audiences, and the responses to them.

    Gatherings are a publication kind: they share audiences, reading, hiding, withdrawal, and comments, and add
    an arrangement (schedule and location). Only One-time gatherings take RSVPs.
    """

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        publication_repository: PublicationRepositoryPort,
        clock: Optional[Callable[[], datetime]] = None,
        notifications: Optional[FellowshipNotificationPublisherPort] = None,
        map_link_destinations_enabled: bool = False,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._publication_repository = publication_repository
        self._clock = clock or (lambda: datetime.now(UTC))
        self._notifications = notifications or NullFellowshipNotificationPublisher()
        self._map_link_destinations_enabled = map_link_destinations_enabled

    # --- Access ----------------------------------------------------------------------------

    async def _require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        caller = await self._group_repository.get_member(fellowship_id=fellowship_id, user_id=end_user.id)
        if caller is None or await self._fellowship_repository.get_by_id(fellowship_id) is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        return caller

    async def _lock_and_require_member(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipMember:
        # Lock first so the caller's role and Group are read in the same serialized step as the change.
        if not await self._fellowship_repository.lock_fellowship(fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        return await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)

    async def _groups_by_id(self, fellowship_id: UUID) -> dict[UUID, FellowshipGroup]:
        return {group.id: group for group in await self._group_repository.list_groups(fellowship_id)}

    @staticmethod
    def _audience_groups(publication: Publication, groups_by_id: dict[UUID, FellowshipGroup]) -> list[FellowshipGroup]:
        """Audience Groups in the Fellowship's Group order (oldest first)."""
        targets = set(publication.audience_group_ids)
        return [group for group in groups_by_id.values() if group.id in targets]

    async def _require_readable(self, caller: FellowshipMember, publication_id: UUID) -> tuple[Publication, list[FellowshipGroup]]:
        """Load a publication the caller may read; anything else is indistinguishable from a missing one."""
        publication = await self._publication_repository.get_publication(fellowship_id=caller.fellowship_id, publication_id=publication_id)
        groups = [] if publication is None else self._audience_groups(publication, await self._groups_by_id(caller.fellowship_id))
        if publication is None or not can_read_publication(caller, publication, groups):
            raise NotFoundException(detail="Publication not found", error_code=FellowshipErrorCode.PUBLICATION_NOT_FOUND.value)
        return publication, groups

    def _notify(
        self, notification_type: NotificationType, *, actor: FellowshipMember, publication: Publication, occurrence_date: Optional[date] = None
    ) -> None:
        """Publish after the write; the audience and author are resolved again at delivery from what committed."""
        self._notifications.publish(
            FellowshipNotificationEvent(
                type=notification_type,
                fellowship_id=publication.fellowship_id,
                actor_user_id=actor.user_id,
                publication_id=publication.id,
                occurrence_date=occurrence_date,
            )
        )

    # --- Results ---------------------------------------------------------------------------

    @staticmethod
    def _rsvp_result(publication: Publication, *, reads_thread: bool, answer: Optional[RsvpAnswer]) -> Optional[RsvpResult]:
        """Regular gatherings (and every other kind) carry no RSVP data at all."""
        if not publication.is_one_time_gathering:
            return None
        counts = publication.rsvp_counts
        return RsvpResult(
            counts=None
            if not reads_thread or counts is None
            else RsvpCountsResult(attending=counts.attending, uncertain=counts.uncertain, unavailable=counts.unavailable),
            viewer_answer=answer,
        )

    @classmethod
    def _result(
        cls,
        caller: FellowshipMember,
        publication: Publication,
        groups: list[FellowshipGroup],
        *,
        has_prayed: bool,
        rules: Optional[Sequence[GatheringRule]],
        rsvp_answer: Optional[RsvpAnswer] = None,
        next_start: Optional[GatheringNextStart] = None,
    ) -> PublicationResult:
        reads_thread = can_read_responses(caller, publication, groups)
        author = None
        if publication.author_user_id is not None:
            author = PublicationAuthorResult(user_id=publication.author_user_id, display_name=publication.author_display_name)
        return PublicationResult(
            id=publication.id,
            fellowship_id=publication.fellowship_id,
            kind=publication.kind,
            title=publication.title,
            body=publication.body,
            lesson_date=publication.lesson_date,
            audience=AudienceResult(
                scope=publication.audience_scope, groups=[AudienceGroupResult(id=group.id, name=group.name, status=group.status) for group in groups]
            ),
            visibility=publication.visibility,
            author=author,
            status=publication.status,
            is_pinned=publication.pinned_at is not None,
            pinned_at=publication.pinned_at,
            created_at=publication.created_at,
            edited_at=publication.edited_at,
            prayer=None
            if publication.prayer_outcome is None
            else PrayerResult(
                outcome=publication.prayer_outcome,
                answered_at=publication.answered_at,
                answer_note=publication.answer_note,
                prayer_count=publication.prayer_count if reads_thread else None,
            ),
            gathering=gathering_to_result(publication.gathering, next_start=next_start, rules=rules),
            rsvp=cls._rsvp_result(publication, reads_thread=reads_thread, answer=rsvp_answer),
            # The own-content path (after a transfer, or while hidden) shows the publication but not its responses.
            comment_count=publication.comment_count if reads_thread else None,
            viewer=PublicationViewerResult(
                can_edit=can_edit_publication(caller, publication, groups),
                can_withdraw=can_withdraw_publication(caller, publication),
                can_hide=can_hide_publication(caller, publication, groups) and publication.status == PublicationStatus.ACTIVE,
                can_report=can_report_publication(caller, publication, groups),
                can_pin=can_pin_publication(caller, publication, groups),
                can_comment=can_comment(caller, publication, groups),
                can_pray=can_pray(caller, publication, groups) and not has_prayed,
                has_prayed=has_prayed,
                can_update_prayer_outcome=can_update_prayer_outcome(caller, publication, groups),
                can_rsvp=can_rsvp(caller, publication, groups),
            ),
        )

    async def _has_prayed(self, caller: FellowshipMember, publication: Publication) -> bool:
        if publication.kind != PublicationKind.PRAYER:
            return False
        return publication.id in await self._publication_repository.prayed_publication_ids(user_id=caller.user_id, publication_ids=[publication.id])

    async def _rsvp_answer(self, caller: FellowshipMember, publication: Publication) -> Optional[RsvpAnswer]:
        if not publication.is_one_time_gathering:
            return None
        answers = await self._publication_repository.rsvp_answers(membership_id=caller.membership_id, publication_ids=[publication.id])
        return answers.get(publication.id)

    async def _rules_by_publication_id(
        self, publications: Sequence[Publication], versions_by_id: Optional[dict[UUID, list[GatheringRuleVersion]]] = None
    ) -> dict[UUID, list[GatheringRule]]:
        """Each Regular gathering's rules from today onward; other kinds and One-time gatherings have none."""
        regular = [item for item in publications if item.gathering is not None and item.gathering.schedule == GatheringSchedule.REGULAR]
        if not regular:
            return {}
        if versions_by_id is None:
            versions_by_id = await self._publication_repository.list_rule_versions_by_publication_ids([item.id for item in regular])
        now = self._clock()
        return {item.id: rules_from_today(item.gathering, versions_by_id.get(item.id, []), now=now) for item in regular if item.gathering is not None}

    async def _reread(self, caller: FellowshipMember, publication_id: UUID) -> PublicationResult:
        publication, groups = await self._require_readable(caller, publication_id)
        rules_by_id = await self._rules_by_publication_id([publication])
        return self._result(
            caller,
            publication,
            groups,
            has_prayed=await self._has_prayed(caller, publication),
            rules=rules_by_id.get(publication.id),
            rsvp_answer=await self._rsvp_answer(caller, publication),
        )

    # --- Parsing ---------------------------------------------------------------------------

    @staticmethod
    def _parse_kind(value: str) -> PublicationKind:
        try:
            return PublicationKind(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="kind must be post, share, announcement, prayer, or gathering", error_code=FellowshipErrorCode.INVALID_PUBLICATION_KIND.value
            ) from exc

    @staticmethod
    def _parse_scope(value: str, group_ids: list[UUID]) -> AudienceScope:
        try:
            scope = AudienceScope(value)
        except ValueError as exc:
            raise BadRequestException(detail="audience scope must be fellowship or groups", error_code=FellowshipErrorCode.INVALID_AUDIENCE.value) from exc
        if scope == AudienceScope.FELLOWSHIP and group_ids:
            raise BadRequestException(detail="A Fellowship-wide audience names no Groups", error_code=FellowshipErrorCode.INVALID_AUDIENCE.value)
        if scope == AudienceScope.GROUPS and (not group_ids or len(set(group_ids)) != len(group_ids)):
            raise BadRequestException(detail="A Group audience names one or more distinct Groups", error_code=FellowshipErrorCode.INVALID_AUDIENCE.value)
        return scope

    @staticmethod
    def _parse_visibility(value: str, kind: PublicationKind, scope: AudienceScope) -> PublicationVisibility:
        """Public reading is never for Prayer requests, Shares, or Group audiences, whoever publishes."""
        try:
            visibility = PublicationVisibility(value)
        except ValueError as exc:
            raise BadRequestException(detail="visibility must be internal or public", error_code=FellowshipErrorCode.INVALID_VISIBILITY.value) from exc
        if visibility == PublicationVisibility.PUBLIC and not is_publicly_publishable(kind, scope):
            raise BadRequestException(
                detail="Only Fellowship-wide Posts, Announcements, and Gatherings can be public",
                error_code=FellowshipErrorCode.PUBLIC_PUBLICATION_NOT_ALLOWED.value,
            )
        return visibility

    @staticmethod
    def _refuse_lesson_date(kind: PublicationKind, lesson_date: Optional[date]) -> None:
        if lesson_date is not None and kind != PublicationKind.SHARE:
            raise BadRequestException(detail="Only Shares link to a Daily lesson date", error_code=FellowshipErrorCode.LESSON_DATE_NOT_ALLOWED.value)

    @staticmethod
    def _clean_optional_text(text: Optional[str]) -> Optional[str]:
        stripped = (text or "").strip()
        return stripped or None

    @staticmethod
    def _invalid_gathering(detail: str) -> BadRequestException:
        return BadRequestException(detail=detail, error_code=FellowshipErrorCode.INVALID_GATHERING.value)

    def _destination_from_command(self, command: Optional[GatheringDestinationCommand]) -> Optional[GatheringDestination]:
        """The submitted destination in its parsed mode; the arrangement rules then check its fields."""
        if command is None:
            return None
        mode = parse_destination_mode(command.mode)
        if mode == GatheringDestinationMode.LINK and not self._map_link_destinations_enabled:
            raise BadRequestException(
                detail="Map-link destinations are not available yet; use an address", error_code=FellowshipErrorCode.GATHERING_MAP_LINKS_DISABLED.value
            )
        coordinates = command.coordinates
        return GatheringDestination(
            mode=mode,
            name=command.name,
            address=command.address,
            map_url=command.map_url,
            coordinates=None if coordinates is None else GatheringCoordinates(latitude=coordinates.latitude, longitude=coordinates.longitude),
        )

    @staticmethod
    def _gathering_differs(new: Gathering, current: Gathering) -> bool:
        """Whether a submitted arrangement changes the stored one, field by field (title and body are not arrangement)."""
        return (
            new.schedule != current.schedule
            or new.time_zone != current.time_zone
            or new.weekday != current.weekday
            or new.start_time != current.start_time
            or new.format != current.format
            or new.destination != current.destination
            or new.online_url != current.online_url
        )

    def _parse_gathering(self, kind: PublicationKind, command: Optional[GatheringCommand], title: Optional[str]) -> Optional[Gathering]:
        """A Gathering needs a title and an arrangement; every other kind refuses one."""
        if kind != PublicationKind.GATHERING:
            if command is not None:
                raise BadRequestException(
                    detail="Only Gatherings carry a schedule and location", error_code=FellowshipErrorCode.GATHERING_DETAILS_NOT_ALLOWED.value
                )
            return None
        if command is None:
            raise self._invalid_gathering("A Gathering needs its schedule and location")
        if title is None:
            raise self._invalid_gathering("A Gathering needs a title")
        try:
            return build_gathering(
                schedule=command.schedule,
                time_zone=command.time_zone,
                weekday=command.weekday,
                start_date=command.start_date,
                start_time=command.start_time,
                format=command.format,
                destination=self._destination_from_command(command.destination),
                online_url=command.online_url,
            )
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc

    @staticmethod
    def _parse_schedule(value: str) -> GatheringSchedule:
        try:
            return GatheringSchedule(value)
        except ValueError as exc:
            raise BadRequestException(detail="gathering_schedule must be regular or one_time", error_code=FellowshipErrorCode.INVALID_GATHERING.value) from exc

    @staticmethod
    def _parse_answer(value: str) -> RsvpAnswer:
        try:
            return RsvpAnswer(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="answer must be attending, uncertain, or unavailable", error_code=FellowshipErrorCode.INVALID_RSVP_ANSWER.value
            ) from exc

    @staticmethod
    def _parse_outcome(value: str) -> PrayerOutcome:
        try:
            return PrayerOutcome(value)
        except ValueError as exc:
            raise BadRequestException(detail="outcome must be ongoing or answered", error_code=FellowshipErrorCode.INVALID_PRAYER_OUTCOME.value) from exc

    @staticmethod
    def _clean_body(body: str) -> str:
        stripped = body.strip()
        if not stripped:
            raise BadRequestException(detail="body must not be blank")
        return stripped

    @staticmethod
    def _refuse_hidden(publication: Publication, detail: str = "Hidden publications take no new responses or changes") -> None:
        if publication.status == PublicationStatus.HIDDEN:
            raise ConflictErrorException(detail=detail, error_code=FellowshipErrorCode.PUBLICATION_HIDDEN.value)

    @staticmethod
    def _refuse_archived(groups: list[FellowshipGroup]) -> None:
        if any(group.status == GroupStatus.ARCHIVED for group in groups):
            raise ConflictErrorException(detail="Archived Groups accept no new or changed publications", error_code=FellowshipErrorCode.GROUP_ARCHIVED.value)

    # --- Reads -----------------------------------------------------------------------------

    @distributed_trace()
    async def audience_options(self, *, auth_user_id: UUID, fellowship_id: UUID, kind: str) -> AudienceOptionsResult:
        """The audiences a composer may offer, computed by the same rule that checks the publish request."""
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        parsed = self._parse_kind(kind)
        groups = [group for group in (await self._groups_by_id(fellowship_id)).values() if can_interact_in_group(caller, group)]
        targetable = [group for group in groups if may_publish(caller, parsed, AudienceScope.GROUPS, [group])]
        fellowship_wide = may_publish(caller, parsed, AudienceScope.FELLOWSHIP, [])
        return AudienceOptionsResult(
            kind=parsed,
            can_publish=fellowship_wide or bool(targetable),
            fellowship_wide=fellowship_wide,
            groups=[AudienceGroupOptionResult(id=group.id, name=group.name) for group in targetable],
            multiple_groups=len(targetable) > 1 and may_publish(caller, parsed, AudienceScope.GROUPS, targetable),
            can_publish_publicly=fellowship_wide and may_publish_publicly(caller, parsed, AudienceScope.FELLOWSHIP),
        )

    def _parse_list_filters(
        self, query: PublicationListQuery, groups_by_id: dict[UUID, FellowshipGroup]
    ) -> tuple[Optional[AudienceScope], Optional[UUID], bool]:
        """Validate ROO-193 list filters. `group_id` implies groups scope; fellowship+group_id is refused."""
        audience_scope: Optional[AudienceScope] = None
        if query.scope is not None:
            try:
                audience_scope = AudienceScope(query.scope)
            except ValueError as exc:
                raise BadRequestException(detail="scope must be fellowship or groups", error_code=FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value) from exc
        audience_group_id = query.group_id
        if audience_group_id is not None:
            if audience_scope == AudienceScope.FELLOWSHIP:
                raise BadRequestException(detail="group_id needs scope=groups or no scope", error_code=FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value)
            if audience_group_id not in groups_by_id:
                raise NotFoundException(detail="Group not found", error_code=FellowshipErrorCode.GROUP_NOT_FOUND.value)
            audience_scope = AudienceScope.GROUPS
        return audience_scope, audience_group_id, bool(query.own)

    @staticmethod
    def _parse_order(value: Optional[str], kind: Optional[PublicationKind]) -> PublicationOrder:
        if value is None:
            return PublicationOrder.PUBLISHED
        try:
            order = PublicationOrder(value)
        except ValueError as exc:
            raise BadRequestException(detail="order must be published or next_start", error_code=FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value) from exc
        if order == PublicationOrder.NEXT_START and kind is not None and kind != PublicationKind.GATHERING:
            raise BadRequestException(
                detail="order=next_start applies to Gatherings only (use kind=gathering or omit kind)",
                error_code=FellowshipErrorCode.INVALID_PUBLICATION_FILTER.value,
            )
        return order

    async def _list_upcoming_gatherings(
        self,
        *,
        caller: FellowshipMember,
        query: PublicationListQuery,
        schedule: Optional[GatheringSchedule],
        groups_by_id: dict[UUID, FellowshipGroup],
        audience_scope: Optional[AudienceScope],
        audience_group_id: Optional[UUID],
        own: bool,
    ) -> PublicationPageResult:
        gatherings = await self._publication_repository.list_readable_gatherings(
            reader=publication_reader(caller, list(groups_by_id.values())),
            pinned=query.pinned,
            gathering_schedule=schedule,
            audience_scope=audience_scope,
            audience_group_id=audience_group_id,
            own=own,
        )
        regular_ids = [item.id for item in gatherings if item.gathering is not None and item.gathering.schedule == GatheringSchedule.REGULAR]
        versions_by_id = await self._publication_repository.list_rule_versions_by_publication_ids(regular_ids)
        exceptions_by_id = await self._publication_repository.list_occurrence_exceptions_by_publication_ids(regular_ids)

        now = self._clock()
        ranked: list[tuple[Publication, GatheringNextStart]] = []
        for item in gatherings:
            if item.gathering is None:
                continue
            resolved = next_gathering_start(item.gathering, versions_by_id.get(item.id, []), exceptions_by_id.get(item.id, []), now=now)
            if resolved is not None:
                ranked.append((item, resolved))

        ranked.sort(key=lambda pair: (pair[1].starts_at, pair[0].created_at, pair[0].id))
        total = len(ranked)
        page_entries = ranked[query.page * query.page_size : (query.page + 1) * query.page_size]
        answers = await self._publication_repository.rsvp_answers(
            membership_id=caller.membership_id, publication_ids=[item.id for item, _ in page_entries if item.is_one_time_gathering]
        )
        rules_by_id = await self._rules_by_publication_id([item for item, _ in page_entries], versions_by_id)
        return PublicationPageResult(
            items=[
                self._result(
                    caller,
                    item,
                    self._audience_groups(item, groups_by_id),
                    has_prayed=False,
                    rules=rules_by_id.get(item.id),
                    rsvp_answer=answers.get(item.id),
                    next_start=resolved,
                )
                for item, resolved in page_entries
            ],
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
        )

    @distributed_trace()
    async def list_publications(self, *, auth_user_id: UUID, query: PublicationListQuery) -> PublicationPageResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=query.fellowship_id)
        kind = None if query.kind is None else self._parse_kind(query.kind)
        schedule = None if query.gathering_schedule is None else self._parse_schedule(query.gathering_schedule)
        order = self._parse_order(query.order, kind)
        groups_by_id = await self._groups_by_id(query.fellowship_id)
        audience_scope, audience_group_id, own = self._parse_list_filters(query, groups_by_id)
        if order == PublicationOrder.NEXT_START:
            return await self._list_upcoming_gatherings(
                caller=caller,
                query=query,
                schedule=schedule,
                groups_by_id=groups_by_id,
                audience_scope=audience_scope,
                audience_group_id=audience_group_id,
                own=own,
            )
        items, total = await self._publication_repository.list_readable(
            reader=publication_reader(caller, list(groups_by_id.values())),
            kind=kind,
            pinned=query.pinned,
            page=query.page,
            page_size=query.page_size,
            gathering_schedule=schedule,
            audience_scope=audience_scope,
            audience_group_id=audience_group_id,
            own=own,
        )
        prayed = await self._publication_repository.prayed_publication_ids(
            user_id=caller.user_id, publication_ids=[item.id for item in items if item.kind == PublicationKind.PRAYER]
        )
        answers = await self._publication_repository.rsvp_answers(
            membership_id=caller.membership_id, publication_ids=[item.id for item in items if item.is_one_time_gathering]
        )
        rules_by_id = await self._rules_by_publication_id(items)
        return PublicationPageResult(
            items=[
                self._result(
                    caller,
                    item,
                    self._audience_groups(item, groups_by_id),
                    has_prayed=item.id in prayed,
                    rules=rules_by_id.get(item.id),
                    rsvp_answer=answers.get(item.id),
                )
                for item in items
            ],
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
        )

    @distributed_trace()
    async def get_publication(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> PublicationResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        return await self._reread(caller, publication_id)

    # --- Mutations -------------------------------------------------------------------------

    @distributed_trace()
    async def publish(self, *, auth_user_id: UUID, command: PublishCommand) -> PublicationResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        kind = self._parse_kind(command.kind)
        scope = self._parse_scope(command.audience_scope, command.audience_group_ids)
        visibility = self._parse_visibility(command.visibility, kind, scope)
        self._refuse_lesson_date(kind, command.lesson_date)
        body = self._clean_body(command.body)
        title = self._clean_optional_text(command.title)
        gathering = self._parse_gathering(kind, command.gathering, title)
        groups_by_id = await self._groups_by_id(command.fellowship_id)
        if any(group_id not in groups_by_id for group_id in command.audience_group_ids):
            # A Group from another Fellowship is not found here, exactly like a Group that never existed.
            raise NotFoundException(detail="Audience Group not found in this Fellowship", error_code=FellowshipErrorCode.GROUP_NOT_FOUND.value)
        groups = [groups_by_id[group_id] for group_id in command.audience_group_ids]
        self._refuse_archived(groups)
        if not may_publish(caller, kind, scope, groups):
            raise ForbiddenException(detail="This audience is not available to you for this kind", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        if visibility == PublicationVisibility.PUBLIC and not may_publish_publicly(caller, kind, scope):
            raise ForbiddenException(detail="Only Owners and Admins publish publicly", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        publication = Publication(
            id=uuid4(),
            fellowship_id=command.fellowship_id,
            kind=kind,
            author_user_id=caller.user_id,
            author_membership_id=caller.membership_id,
            author_display_name=caller.display_name,
            title=title,
            body=body,
            lesson_date=command.lesson_date,
            audience_scope=scope,
            audience_group_ids=command.audience_group_ids,
            visibility=visibility,
            prayer_outcome=PrayerOutcome.ONGOING if kind == PublicationKind.PRAYER else None,
            created_at=self._clock(),
            gathering=gathering,
            rsvp_counts=RsvpCounts() if gathering is not None and gathering.schedule == GatheringSchedule.ONE_TIME else None,
        )
        await self._publication_repository.insert_publication(publication)
        # Announcements and One-time gatherings/activities push; ordinary Posts, Shares, and Regular gatherings never do.
        if kind == PublicationKind.ANNOUNCEMENT:
            self._notify(NotificationType.ANNOUNCEMENT_PUBLISHED, actor=caller, publication=publication)
        elif publication.is_one_time_gathering:
            self._notify(NotificationType.GATHERING_PUBLISHED, actor=caller, publication=publication)
        # A new publication has no dated rules yet.
        rules_by_id = await self._rules_by_publication_id([publication], versions_by_id={})
        return self._result(caller, publication, groups, has_prayed=False, rules=rules_by_id.get(publication.id))

    @distributed_trace()
    async def edit(self, *, auth_user_id: UUID, command: EditPublicationCommand) -> PublicationResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, groups = await self._require_readable(caller, command.publication_id)
        if not is_author(caller, publication):
            raise ForbiddenException(detail="Only the author edits a publication", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        self._refuse_hidden(publication, "Hidden publications cannot be edited")
        self._refuse_archived(groups)
        self._refuse_lesson_date(publication.kind, command.lesson_date)
        title = self._clean_optional_text(command.title)
        body = self._clean_body(command.body)
        gathering = self._parse_gathering(publication.kind, command.gathering, title)
        if gathering is not None and publication.gathering is not None and gathering.schedule != publication.gathering.schedule:
            raise BadRequestException(
                detail="A Regular gathering cannot become a One-time one, or the reverse; publish a new Gathering",
                error_code=FellowshipErrorCode.GATHERING_SCHEDULE_FIXED.value,
            )
        # A Regular gathering's weekly rule is never rewritten in place: dated rule-changes and occurrence-changes own it (ROO-137).
        if (
            gathering is not None
            and publication.gathering is not None
            and publication.gathering.schedule == GatheringSchedule.REGULAR
            and self._gathering_differs(gathering, publication.gathering)
        ):
            raise BadRequestException(
                detail="Use occurrence-changes or rule-changes for Regular gatherings", error_code=FellowshipErrorCode.USE_GATHERING_CHANGE.value
            )
        if not can_edit_publication(caller, publication, groups):
            raise ForbiddenException(
                detail="You can no longer publish to this audience; withdraw it or publish anew", error_code=FellowshipErrorCode.PERMISSION_DENIED.value
            )
        await self._publication_repository.update_content(
            publication_id=publication.id, title=title, body=body, lesson_date=command.lesson_date, edited_at=self._clock()
        )
        # Only a One-time gathering's arrangement is replaced here; an unchanged Regular arrangement needs no write.
        if gathering is not None and publication.gathering is not None and publication.gathering.schedule == GatheringSchedule.ONE_TIME:
            await self._publication_repository.update_gathering(publication_id=publication.id, gathering=gathering)
            # Only a real change of time, place, or link notifies; a text edit or a repeated save does not.
            if gathering != publication.gathering:
                self._notify(NotificationType.GATHERING_SCHEDULE_CHANGED, actor=caller, publication=publication)
        return await self._reread(caller, publication.id)

    @distributed_trace()
    async def withdraw(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> None:
        """The author's removal; repeating it is harmless. Managers hide instead."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        publication = await self._publication_repository.get_publication(fellowship_id=fellowship_id, publication_id=publication_id)
        if publication is not None and publication.status == PublicationStatus.WITHDRAWN and is_author(caller, publication):
            return
        publication, _ = await self._require_readable(caller, publication_id)
        if not can_withdraw_publication(caller, publication):
            raise ForbiddenException(detail="Only the author withdraws a publication", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._publication_repository.set_status(
            publication_id=publication.id, status=PublicationStatus.WITHDRAWN, changed_at=self._clock(), changed_by_user_id=caller.user_id
        )

    @distributed_trace()
    async def hide(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> None:
        """Hide a whole publication without rewriting it; repeating it is harmless."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        publication = await self._publication_repository.get_publication(fellowship_id=fellowship_id, publication_id=publication_id)
        groups = [] if publication is None else self._audience_groups(publication, await self._groups_by_id(fellowship_id))
        if publication is not None and can_hide_publication(caller, publication, groups):
            if publication.status == PublicationStatus.ACTIVE:
                await self._publication_repository.set_status(
                    publication_id=publication.id, status=PublicationStatus.HIDDEN, changed_at=self._clock(), changed_by_user_id=caller.user_id
                )
            return
        if publication is not None and can_read_publication(caller, publication, groups):
            raise ForbiddenException(
                detail="Owners and Admins hide this publication; Group Leaders hide only their own single-Group publications",
                error_code=FellowshipErrorCode.PERMISSION_DENIED.value,
            )
        raise NotFoundException(detail="Publication not found", error_code=FellowshipErrorCode.PUBLICATION_NOT_FOUND.value)

    async def _set_pin(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID, pinned: bool) -> PublicationResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        publication, groups = await self._require_readable(caller, publication_id)
        if publication.kind != PublicationKind.ANNOUNCEMENT:
            raise BadRequestException(detail="Only Announcements are pinned", error_code=FellowshipErrorCode.PUBLICATION_NOT_PINNABLE.value)
        self._refuse_hidden(publication, "Hidden publications cannot be pinned")
        self._refuse_archived(groups)
        if not can_pin_publication(caller, publication, groups):
            raise ForbiddenException(detail="You cannot pin Announcements for this audience", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        if pinned != (publication.pinned_at is not None):
            await self._publication_repository.set_pinned(
                publication_id=publication.id, pinned_at=self._clock() if pinned else None, pinned_by_user_id=caller.user_id if pinned else None
            )
        return await self._reread(caller, publication.id)

    @distributed_trace()
    async def pin(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> PublicationResult:
        return await self._set_pin(auth_user_id=auth_user_id, fellowship_id=fellowship_id, publication_id=publication_id, pinned=True)

    @distributed_trace()
    async def unpin(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> PublicationResult:
        return await self._set_pin(auth_user_id=auth_user_id, fellowship_id=fellowship_id, publication_id=publication_id, pinned=False)

    # --- Prayer requests -------------------------------------------------------------------

    @staticmethod
    def _refuse_non_prayer(publication: Publication) -> None:
        if publication.kind != PublicationKind.PRAYER:
            raise BadRequestException(detail="Only Prayer requests take prayer and outcomes", error_code=FellowshipErrorCode.NOT_A_PRAYER_REQUEST.value)

    @staticmethod
    def _require_thread(caller: FellowshipMember, publication: Publication, groups: list[FellowshipGroup]) -> None:
        """The author's own-content path reads the publication but not its responses."""
        if not can_read_responses(caller, publication, groups):
            raise ForbiddenException(
                detail="Responses follow the publication's audience, which you are no longer in", error_code=FellowshipErrorCode.PERMISSION_DENIED.value
            )

    @distributed_trace()
    async def update_prayer_outcome(self, *, auth_user_id: UUID, command: UpdatePrayerOutcomeCommand) -> PublicationResult:
        """The author marks the request answered (with an optional note) or ongoing again. Withdrawal is a separate action."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, groups = await self._require_readable(caller, command.publication_id)
        self._refuse_non_prayer(publication)
        if not is_author(caller, publication):
            raise ForbiddenException(detail="Only the author updates a Prayer request's outcome", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        self._refuse_hidden(publication)
        self._refuse_archived(groups)
        outcome = self._parse_outcome(command.outcome)
        note = self._clean_optional_text(command.answer_note)
        if note is not None and outcome != PrayerOutcome.ANSWERED:
            raise BadRequestException(detail="Only an answered Prayer request carries a note", error_code=FellowshipErrorCode.INVALID_PRAYER_OUTCOME.value)
        if not can_update_prayer_outcome(caller, publication, groups):
            raise ForbiddenException(
                detail="You can no longer publish to this audience; withdraw it or publish anew", error_code=FellowshipErrorCode.PERMISSION_DENIED.value
            )
        answered_at = None
        if outcome == PrayerOutcome.ANSWERED:
            answered_at = publication.answered_at if publication.prayer_outcome == PrayerOutcome.ANSWERED else self._clock()
        await self._publication_repository.set_prayer_outcome(publication_id=publication.id, outcome=outcome, answered_at=answered_at, answer_note=note)
        return await self._reread(caller, publication.id)

    @distributed_trace()
    async def pray(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID) -> PublicationResult:
        """Mark "prayed" once per End user and request; repeating it or retrying succeeds and counts nothing new."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        publication, groups = await self._require_readable(caller, publication_id)
        self._refuse_non_prayer(publication)
        self._require_thread(caller, publication, groups)
        if await self._has_prayed(caller, publication):
            return self._result(caller, publication, groups, has_prayed=True, rules=None)
        self._refuse_hidden(publication)
        self._refuse_archived(groups)
        if publication.prayer_outcome == PrayerOutcome.ANSWERED:
            raise ConflictErrorException(detail="This Prayer request has been answered", error_code=FellowshipErrorCode.PRAYER_ANSWERED.value)
        if not can_pray(caller, publication, groups):
            raise ForbiddenException(detail="You cannot pray for this request", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._publication_repository.add_prayer(publication_id=publication.id, user_id=caller.user_id)
        self._notify(NotificationType.PRAYER_RECEIVED, actor=caller, publication=publication)
        return await self._reread(caller, publication.id)

    # --- Gatherings -----------------------------------------------------------------------

    @distributed_trace()
    async def rsvp(self, *, auth_user_id: UUID, command: RsvpCommand) -> PublicationResult:
        """Answer a One-time gathering; a new answer replaces the caller's previous one. Regular gatherings refuse it."""
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, groups = await self._require_readable(caller, command.publication_id)
        if not publication.is_one_time_gathering:
            raise BadRequestException(
                detail="Only One-time gatherings take RSVPs; Regular gatherings never do", error_code=FellowshipErrorCode.NOT_A_ONE_TIME_GATHERING.value
            )
        answer = self._parse_answer(command.answer)
        self._require_thread(caller, publication, groups)
        self._refuse_hidden(publication)
        self._refuse_archived(groups)
        if not can_rsvp(caller, publication, groups):
            raise ForbiddenException(detail="You cannot answer this gathering", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._publication_repository.set_rsvp(
            publication_id=publication.id, user_id=caller.user_id, membership_id=caller.membership_id, answer=answer, answered_at=self._clock()
        )
        return await self._reread(caller, publication.id)

    # --- Regular gathering occurrences and dated rules (ROO-137) ---------------------------

    @staticmethod
    def _occurrence_result(occurrence: EffectiveOccurrence) -> EffectiveOccurrenceResult:
        return EffectiveOccurrenceResult(
            original_date=occurrence.original_date,
            start_date=occurrence.start_date,
            start_time=occurrence.start_time,
            starts_at=occurrence.starts_at(),
            time_zone=occurrence.time_zone,
            format=occurrence.format,
            destination=_destination_result(occurrence.destination),
            online=None if occurrence.online_url is None else GatheringOnlineResult(url=occurrence.online_url),
            is_cancelled=occurrence.is_cancelled,
            has_exception=occurrence.has_exception,
        )

    @staticmethod
    def _parse_occurrence_action(value: str) -> OccurrenceChangeAction:
        try:
            return OccurrenceChangeAction(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="action must be reschedule, update, cancel, or restore", error_code=FellowshipErrorCode.INVALID_OCCURRENCE_CHANGE.value
            ) from exc

    @staticmethod
    def _invalid_occurrence_change(detail: str) -> BadRequestException:
        return BadRequestException(detail=detail, error_code=FellowshipErrorCode.INVALID_OCCURRENCE_CHANGE.value)

    def _require_regular_gathering(self, publication: Publication) -> Gathering:
        gathering = publication.gathering
        if publication.kind != PublicationKind.GATHERING or gathering is None or gathering.schedule != GatheringSchedule.REGULAR:
            raise BadRequestException(
                detail="Only a Regular gathering has occurrences and dated rules", error_code=FellowshipErrorCode.NOT_A_REGULAR_GATHERING.value
            )
        return gathering

    async def _load_regular_change(self, caller: FellowshipMember, publication_id: UUID) -> tuple[Publication, Gathering]:
        """A Regular gathering the caller may change: the author, still able to publish to the same audience, not hidden or archived."""
        publication, groups = await self._require_readable(caller, publication_id)
        gathering = self._require_regular_gathering(publication)
        if not is_author(caller, publication):
            raise ForbiddenException(detail="Only the organizer changes a gathering", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        self._refuse_hidden(publication, "Hidden gatherings cannot be changed")
        self._refuse_archived(groups)
        if not can_edit_publication(caller, publication, groups):
            raise ForbiddenException(
                detail="You can no longer publish to this audience; withdraw it or publish anew", error_code=FellowshipErrorCode.PERMISSION_DENIED.value
            )
        return publication, gathering

    def _build_occurrence_exception(
        self, command: OccurrenceChangeCommand, action: OccurrenceChangeAction, arrangement: Gathering
    ) -> GatheringOccurrenceException:
        try:
            if action == OccurrenceChangeAction.CANCEL:
                return build_cancelled_exception(command.original_date)
            if action == OccurrenceChangeAction.RESCHEDULE and command.start_date is None:
                raise self._invalid_occurrence_change("A reschedule needs a new start date")
            moved_date = command.start_date if action == OccurrenceChangeAction.RESCHEDULE else None
            return build_override_exception(
                original_date=command.original_date,
                start_date=moved_date,
                start_time=command.start_time,
                format=command.format,
                destination=self._destination_from_command(command.destination),
                online_url=command.online_url,
                arrangement=arrangement,
            )
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc

    def _plan_occurrence_change(
        self, gathering: Gathering, versions: list[GatheringRuleVersion], exceptions: list[GatheringOccurrenceException], command: OccurrenceChangeCommand
    ) -> tuple[GatheringChangePreviewResult, OccurrenceChangeAction, Optional[GatheringOccurrenceException]]:
        action = self._parse_occurrence_action(command.action)
        original_date = command.original_date
        has_exception = any(item.original_date == original_date for item in exceptions)
        if not has_exception and not occurrence_matches_rule(gathering, versions, original_date):
            raise NotFoundException(detail="No such occurrence under the current rules", error_code=FellowshipErrorCode.OCCURRENCE_NOT_FOUND.value)
        new_exception: Optional[GatheringOccurrenceException] = None
        if action == OccurrenceChangeAction.RESTORE:
            if not has_exception:
                raise self._invalid_occurrence_change("This occurrence has no exception to restore")
        else:
            arrangement = rule_for_date(gathering, versions, original_date)
            new_exception = self._build_occurrence_exception(command, action, arrangement)
        after_exceptions = [item for item in exceptions if item.original_date != original_date]
        if new_exception is not None:
            after_exceptions = [*after_exceptions, new_exception]
        moved_date = new_exception.start_date if (new_exception is not None and new_exception.start_date is not None) else original_date
        window_from = min(original_date, moved_date)
        window_to = max(original_date, moved_date) + timedelta(weeks=GATHERING_OCCURRENCE_PREVIEW_WEEKS_DEFAULT)
        try:
            before = expand_occurrences(gathering, versions, exceptions, range_from=window_from, range_to=window_to)
            after = expand_occurrences(gathering, versions, after_exceptions, range_from=window_from, range_to=window_to)
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc
        preview = GatheringChangePreviewResult(
            before=[self._occurrence_result(item) for item in before], after=[self._occurrence_result(item) for item in after], preserved_exceptions=[]
        )
        return preview, action, new_exception

    def _plan_rule_change(
        self, gathering: Gathering, versions: list[GatheringRuleVersion], exceptions: list[GatheringOccurrenceException], command: RuleChangeCommand
    ) -> tuple[GatheringChangePreviewResult, GatheringRuleVersion]:
        preview_weeks = command.preview_weeks if command.preview_weeks is not None else GATHERING_OCCURRENCE_PREVIEW_WEEKS_DEFAULT
        if preview_weeks < 1 or preview_weeks > GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX:
            raise self._invalid_occurrence_change(f"preview_weeks must be between 1 and {GATHERING_OCCURRENCE_PREVIEW_WEEKS_MAX}")
        if command.effective_from < local_today(gathering.time_zone, self._clock()):
            raise self._invalid_occurrence_change("effective_from must be today or later in the gathering's time zone")
        if conflicting_future_rule(versions, command.effective_from) is not None:
            raise ConflictErrorException(
                detail="A later rule change already takes effect on or after this date", error_code=FellowshipErrorCode.CONFLICTING_GATHERING_RULE.value
            )
        try:
            new_version = build_rule_version(
                effective_from=command.effective_from,
                time_zone=command.time_zone,
                weekday=command.weekday,
                start_time=command.start_time,
                format=command.format,
                destination=self._destination_from_command(command.destination),
                online_url=command.online_url,
            )
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc
        window_from = command.effective_from
        window_to = command.effective_from + timedelta(weeks=preview_weeks) - timedelta(days=1)
        after_versions = [*versions, new_version]
        preserved_dates = {item.original_date for item in exceptions if item.original_date >= command.effective_from}
        preserved_range_to = max([window_to, *preserved_dates]) if preserved_dates else window_to
        try:
            before = expand_occurrences(gathering, versions, exceptions, range_from=window_from, range_to=window_to)
            after = expand_occurrences(gathering, after_versions, exceptions, range_from=window_from, range_to=window_to)
            preserved = [
                item
                for item in expand_occurrences(gathering, after_versions, exceptions, range_from=command.effective_from, range_to=preserved_range_to)
                if item.has_exception and item.original_date in preserved_dates
            ]
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc
        preview = GatheringChangePreviewResult(
            before=[self._occurrence_result(item) for item in before],
            after=[self._occurrence_result(item) for item in after],
            preserved_exceptions=[self._occurrence_result(item) for item in preserved],
        )
        return preview, new_version

    def _require_occurrence_page(self, query: OccurrenceListQuery) -> None:
        if query.limit < OCCURRENCE_PAGE_LIMIT_MIN or query.limit > OCCURRENCE_PAGE_LIMIT_MAX:
            raise BadRequestException(
                detail=f"limit must be between {OCCURRENCE_PAGE_LIMIT_MIN} and {OCCURRENCE_PAGE_LIMIT_MAX}",
                error_code=FellowshipErrorCode.INVALID_OCCURRENCE_PAGE.value,
            )

    async def _page_occurrences(self, publication: Publication, query: OccurrenceListQuery) -> OccurrenceListResult:
        """A Regular gathering's forward page of future occurrences; dated rules and exceptions applied; never RSVP."""
        self._require_occurrence_page(query)
        gathering = self._require_regular_gathering(publication)
        versions = await self._publication_repository.list_rule_versions(publication.id)
        exceptions = await self._publication_repository.list_occurrence_exceptions(publication.id)
        try:
            occurrences, next_after = page_forward_occurrences(
                gathering, versions, exceptions, after=query.after, limit=query.limit, today=local_today(gathering.time_zone, self._clock())
            )
        except GatheringRuleError as exc:
            raise self._invalid_gathering(str(exc)) from exc
        return OccurrenceListResult(items=[self._occurrence_result(item) for item in occurrences], next_after=next_after)

    @distributed_trace()
    async def list_occurrences(self, *, auth_user_id: UUID, query: OccurrenceListQuery) -> OccurrenceListResult:
        """Forward page of a Regular gathering's future occurrences for the caller; never RSVP."""
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=query.fellowship_id)
        publication, _ = await self._require_readable(caller, query.publication_id)
        return await self._page_occurrences(publication, query)

    @distributed_trace()
    async def preview_occurrence_change(self, *, auth_user_id: UUID, command: OccurrenceChangeCommand) -> GatheringChangePreviewResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        _, gathering = await self._load_regular_change(caller, command.publication_id)
        versions = await self._publication_repository.list_rule_versions(command.publication_id)
        exceptions = await self._publication_repository.list_occurrence_exceptions(command.publication_id)
        preview, _, _ = self._plan_occurrence_change(gathering, versions, exceptions, command)
        return preview

    @distributed_trace()
    async def apply_occurrence_change(self, *, auth_user_id: UUID, command: OccurrenceChangeCommand) -> GatheringChangePreviewResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, gathering = await self._load_regular_change(caller, command.publication_id)
        versions = await self._publication_repository.list_rule_versions(command.publication_id)
        exceptions = await self._publication_repository.list_occurrence_exceptions(command.publication_id)
        preview, action, new_exception = self._plan_occurrence_change(gathering, versions, exceptions, command)
        if action == OccurrenceChangeAction.RESTORE:
            await self._publication_repository.delete_occurrence_exception(publication_id=publication.id, original_date=command.original_date)
        else:
            await self._publication_repository.upsert_occurrence_exception(
                publication_id=publication.id, fellowship_id=publication.fellowship_id, exception=new_exception
            )
        # A retried change finds the same exception already stored and notifies nobody again.
        if new_exception not in exceptions:
            change = NotificationType.GATHERING_CANCELLED if action == OccurrenceChangeAction.CANCEL else NotificationType.GATHERING_SCHEDULE_CHANGED
            self._notify(change, actor=caller, publication=publication, occurrence_date=command.original_date)
        return preview

    @distributed_trace()
    async def preview_rule_change(self, *, auth_user_id: UUID, command: RuleChangeCommand) -> GatheringChangePreviewResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        _, gathering = await self._load_regular_change(caller, command.publication_id)
        versions = await self._publication_repository.list_rule_versions(command.publication_id)
        exceptions = await self._publication_repository.list_occurrence_exceptions(command.publication_id)
        preview, _ = self._plan_rule_change(gathering, versions, exceptions, command)
        return preview

    @distributed_trace()
    async def apply_rule_change(self, *, auth_user_id: UUID, command: RuleChangeCommand) -> GatheringChangePreviewResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, gathering = await self._load_regular_change(caller, command.publication_id)
        versions = await self._publication_repository.list_rule_versions(command.publication_id)
        exceptions = await self._publication_repository.list_occurrence_exceptions(command.publication_id)
        preview, new_version = self._plan_rule_change(gathering, versions, exceptions, command)
        await self._publication_repository.insert_rule_version(publication_id=publication.id, fellowship_id=publication.fellowship_id, version=new_version)
        self._notify(NotificationType.GATHERING_SCHEDULE_CHANGED, actor=caller, publication=publication)
        return preview

    # --- Comments and Encouragements -------------------------------------------------------

    @staticmethod
    def _comment_result(caller: FellowshipMember, comment: PublicationComment) -> CommentResult:
        return CommentResult(
            id=comment.id,
            publication_id=comment.publication_id,
            body=comment.body,
            author=PublicationAuthorResult(user_id=comment.author_user_id, display_name=comment.author_display_name),
            created_at=comment.created_at,
            viewer=CommentViewerResult(can_withdraw=can_withdraw_comment(caller, comment)),
        )

    @distributed_trace()
    async def list_comments(self, *, auth_user_id: UUID, query: CommentListQuery) -> CommentPageResult:
        """Oldest first. Only readers of the publication's audience see its thread."""
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=query.fellowship_id)
        publication, groups = await self._require_readable(caller, query.publication_id)
        self._require_thread(caller, publication, groups)
        items, total = await self._publication_repository.list_comments(publication_id=publication.id, page=query.page, page_size=query.page_size)
        return CommentPageResult(
            items=[self._comment_result(caller, item) for item in items],
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
        )

    @distributed_trace()
    async def add_comment(self, *, auth_user_id: UUID, command: AddCommentCommand) -> CommentResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, groups = await self._require_readable(caller, command.publication_id)
        self._require_thread(caller, publication, groups)
        self._refuse_hidden(publication)
        self._refuse_archived(groups)
        body = self._clean_body(command.body)
        if not can_comment(caller, publication, groups):
            raise ForbiddenException(detail="You cannot comment on this publication", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        comment = PublicationComment(
            id=uuid4(),
            publication_id=publication.id,
            fellowship_id=publication.fellowship_id,
            author_user_id=caller.user_id,
            author_membership_id=caller.membership_id,
            author_display_name=caller.display_name,
            body=body,
            created_at=self._clock(),
        )
        await self._publication_repository.insert_comment(comment)
        self._notify(NotificationType.COMMENT_CREATED, actor=caller, publication=publication)
        return self._comment_result(caller, comment)

    @distributed_trace()
    async def withdraw_comment(self, *, auth_user_id: UUID, fellowship_id: UUID, publication_id: UUID, comment_id: UUID) -> None:
        """The comment author's own removal; repeating it is harmless.

        Like a publication's own-content path, it works even where the author can no longer read the thread
        (transfer, archive, hiding): it reveals nothing and never leaves someone unable to take back their words.
        """
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=fellowship_id)
        comment = await self._publication_repository.get_comment(fellowship_id=fellowship_id, publication_id=publication_id, comment_id=comment_id)
        if comment is not None and is_comment_author(caller, comment):
            if can_withdraw_comment(caller, comment):
                await self._publication_repository.withdraw_comment(comment_id=comment.id, withdrawn_at=self._clock())
            return
        publication, groups = await self._require_readable(caller, publication_id)
        if comment is None or comment.status == CommentStatus.WITHDRAWN or not can_read_responses(caller, publication, groups):
            raise NotFoundException(detail="Comment not found", error_code=FellowshipErrorCode.COMMENT_NOT_FOUND.value)
        raise ForbiddenException(detail="Only the author withdraws a comment", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)

    # --- Public reads (ROO-139) ------------------------------------------------------------

    async def _require_fellowship(self, fellowship_id: UUID) -> Fellowship:
        """A dissolved or unknown Fellowship has no public reads. Discoverability plays no part."""
        fellowship = await self._fellowship_repository.get_by_id(fellowship_id)
        if fellowship is None:
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        return fellowship

    async def _require_public(self, fellowship_id: UUID, publication_id: UUID) -> tuple[Fellowship, Publication]:
        """An unpublished, internal, hidden, or withdrawn publication is indistinguishable from a missing one."""
        fellowship = await self._require_fellowship(fellowship_id)
        publication = await self._publication_repository.get_publication(fellowship_id=fellowship_id, publication_id=publication_id)
        if publication is None or not can_read_publicly(publication):
            raise NotFoundException(detail="Publication not found", error_code=FellowshipErrorCode.PUBLICATION_NOT_FOUND.value)
        return fellowship, publication

    @classmethod
    def _public_gathering(cls, gathering: Optional[Gathering], rules: Optional[Sequence[GatheringRule]]) -> Optional[GatheringResult]:
        """The arrangement and its rules without join links: a meeting link (often with a passcode) is for members only."""
        result = gathering_to_result(gathering, rules=rules)
        if result is None:
            return None
        public_rules = None if result.rules is None else [rule.model_copy(update={"online": None}) for rule in result.rules]
        return result.model_copy(update={"online": None, "rules": public_rules})

    @classmethod
    def _public_result(cls, fellowship: Fellowship, publication: Publication, rules: Optional[Sequence[GatheringRule]]) -> PublicPublicationResult:
        """Built field by field from what is safe to show anyone, so nothing internal can slip through by default."""
        return PublicPublicationResult(
            id=publication.id,
            fellowship=PublicFellowshipResult(id=fellowship.id, name=fellowship.name),
            kind=publication.kind,
            title=publication.title,
            body=publication.body,
            author=None if publication.author_user_id is None else PublicAuthorResult(display_name=publication.author_display_name),
            is_pinned=publication.pinned_at is not None,
            created_at=publication.created_at,
            edited_at=publication.edited_at,
            gathering=cls._public_gathering(publication.gathering, rules),
        )

    @classmethod
    def _parse_public_kind(cls, value: str) -> PublicationKind:
        kind = cls._parse_kind(value)
        if kind not in PUBLIC_PUBLICATION_KINDS:
            raise BadRequestException(detail="kind must be post, announcement, or gathering", error_code=FellowshipErrorCode.INVALID_PUBLICATION_KIND.value)
        return kind

    @distributed_trace()
    async def list_public_publications(self, *, query: PublicPublicationListQuery) -> PublicPublicationPageResult:
        """Anyone's view of one Fellowship's public publications: pinned first, then newest."""
        fellowship = await self._require_fellowship(query.fellowship_id)
        kind = None if query.kind is None else self._parse_public_kind(query.kind)
        schedule = None if query.gathering_schedule is None else self._parse_schedule(query.gathering_schedule)
        items, total = await self._publication_repository.list_public(
            fellowship_id=query.fellowship_id, kind=kind, gathering_schedule=schedule, page=query.page, page_size=query.page_size
        )
        rules_by_id = await self._rules_by_publication_id(items)
        return PublicPublicationPageResult(
            items=[self._public_result(fellowship, item, rules_by_id.get(item.id)) for item in items],
            page=query.page,
            page_size=query.page_size,
            total=total,
            total_pages=(total + query.page_size - 1) // query.page_size,
        )

    @distributed_trace()
    async def get_public_publication(self, *, fellowship_id: UUID, publication_id: UUID) -> PublicPublicationResult:
        fellowship, publication = await self._require_public(fellowship_id, publication_id)
        rules_by_id = await self._rules_by_publication_id([publication])
        return self._public_result(fellowship, publication, rules_by_id.get(publication.id))

    @distributed_trace()
    async def list_public_occurrences(self, *, query: OccurrenceListQuery) -> OccurrenceListResult:
        """A public Regular gathering's forward occurrence page; the same paging members see, without the join link."""
        _, publication = await self._require_public(query.fellowship_id, query.publication_id)
        occurrences = await self._page_occurrences(publication, query)
        # Like the arrangement, public occurrences never carry the join link.
        return OccurrenceListResult(items=[item.model_copy(update={"online": None}) for item in occurrences.items], next_after=occurrences.next_after)
