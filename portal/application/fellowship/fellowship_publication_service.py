"""Publish, read, edit, withdraw, hide, and pin publications; pray, mark outcomes, and comment (ADR 0017, ROO-131, ROO-133).

Rules live in `portal.domain.fellowship.publication_policies`; this service loads the caller's current
membership and the Fellowship's Groups, applies them, and picks the error a client can act on.
Mutations lock the Fellowship row first, the lock Group transfer and archive take, so a publication can
never land in a Group that is being archived or be edited by an author who is being moved out.
"""

from datetime import UTC, date, datetime
from typing import Callable, Optional
from uuid import UUID, uuid4

from portal.application.fellowship.commands import (
    AddCommentCommand,
    CommentListQuery,
    EditPublicationCommand,
    PublicationListQuery,
    PublishCommand,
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
    PrayerResult,
    PublicationAuthorResult,
    PublicationPageResult,
    PublicationResult,
    PublicationViewerResult,
)
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import AudienceScope, CommentStatus, FellowshipErrorCode, GroupStatus, PrayerOutcome, PublicationKind, PublicationStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, Publication, PublicationComment
from portal.domain.fellowship.policies import can_interact_in_group
from portal.domain.fellowship.ports import FellowshipGroupRepositoryPort, FellowshipRepositoryPort, PublicationRepositoryPort
from portal.domain.fellowship.publication_policies import (
    can_comment,
    can_edit_publication,
    can_hide_publication,
    can_pin_publication,
    can_pray,
    can_read_publication,
    can_read_responses,
    can_update_prayer_outcome,
    can_withdraw_comment,
    can_withdraw_publication,
    is_author,
    is_comment_author,
    may_publish,
    publication_reader,
)
from portal.exceptions.responses import BadRequestException, ConflictErrorException, ForbiddenException, NotFoundException, UnauthorizedException
from portal.libs.tracing.distributed_trace import distributed_trace


class FellowshipPublicationService:
    """Internal publications with explicit Fellowship, single-Group, or multi-Group audiences, and the responses to them."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        group_repository: FellowshipGroupRepositoryPort,
        publication_repository: PublicationRepositoryPort,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._group_repository = group_repository
        self._publication_repository = publication_repository
        self._clock = clock or (lambda: datetime.now(UTC))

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

    # --- Results ---------------------------------------------------------------------------

    @staticmethod
    def _result(caller: FellowshipMember, publication: Publication, groups: list[FellowshipGroup], *, has_prayed: bool) -> PublicationResult:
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
            # The own-content path (after a transfer, or while hidden) shows the publication but not its responses.
            comment_count=publication.comment_count if reads_thread else None,
            viewer=PublicationViewerResult(
                can_edit=can_edit_publication(caller, publication, groups),
                can_withdraw=can_withdraw_publication(caller, publication),
                can_hide=can_hide_publication(caller, publication, groups) and publication.status == PublicationStatus.ACTIVE,
                can_pin=can_pin_publication(caller, publication, groups),
                can_comment=can_comment(caller, publication, groups),
                can_pray=can_pray(caller, publication, groups) and not has_prayed,
                has_prayed=has_prayed,
                can_update_prayer_outcome=can_update_prayer_outcome(caller, publication, groups),
            ),
        )

    async def _has_prayed(self, caller: FellowshipMember, publication: Publication) -> bool:
        if publication.kind != PublicationKind.PRAYER:
            return False
        return publication.id in await self._publication_repository.prayed_publication_ids(user_id=caller.user_id, publication_ids=[publication.id])

    async def _reread(self, caller: FellowshipMember, publication_id: UUID) -> PublicationResult:
        publication, groups = await self._require_readable(caller, publication_id)
        return self._result(caller, publication, groups, has_prayed=await self._has_prayed(caller, publication))

    # --- Parsing ---------------------------------------------------------------------------

    @staticmethod
    def _parse_kind(value: str) -> PublicationKind:
        try:
            return PublicationKind(value)
        except ValueError as exc:
            raise BadRequestException(
                detail="kind must be post, share, announcement, or prayer", error_code=FellowshipErrorCode.INVALID_PUBLICATION_KIND.value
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
    def _refuse_lesson_date(kind: PublicationKind, lesson_date: Optional[date]) -> None:
        if lesson_date is not None and kind != PublicationKind.SHARE:
            raise BadRequestException(detail="Only Shares link to a Daily lesson date", error_code=FellowshipErrorCode.LESSON_DATE_NOT_ALLOWED.value)

    @staticmethod
    def _clean_optional_text(text: Optional[str]) -> Optional[str]:
        stripped = (text or "").strip()
        return stripped or None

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
        )

    @distributed_trace()
    async def list_publications(self, *, auth_user_id: UUID, query: PublicationListQuery) -> PublicationPageResult:
        caller = await self._require_member(auth_user_id=auth_user_id, fellowship_id=query.fellowship_id)
        kind = None if query.kind is None else self._parse_kind(query.kind)
        groups_by_id = await self._groups_by_id(query.fellowship_id)
        items, total = await self._publication_repository.list_readable(
            reader=publication_reader(caller, list(groups_by_id.values())), kind=kind, pinned=query.pinned, page=query.page, page_size=query.page_size
        )
        prayed = await self._publication_repository.prayed_publication_ids(
            user_id=caller.user_id, publication_ids=[item.id for item in items if item.kind == PublicationKind.PRAYER]
        )
        return PublicationPageResult(
            items=[self._result(caller, item, self._audience_groups(item, groups_by_id), has_prayed=item.id in prayed) for item in items],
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
        self._refuse_lesson_date(kind, command.lesson_date)
        body = self._clean_body(command.body)
        groups_by_id = await self._groups_by_id(command.fellowship_id)
        if any(group_id not in groups_by_id for group_id in command.audience_group_ids):
            # A Group from another Fellowship is not found here, exactly like a Group that never existed.
            raise NotFoundException(detail="Audience Group not found in this Fellowship", error_code=FellowshipErrorCode.GROUP_NOT_FOUND.value)
        groups = [groups_by_id[group_id] for group_id in command.audience_group_ids]
        self._refuse_archived(groups)
        if not may_publish(caller, kind, scope, groups):
            raise ForbiddenException(detail="This audience is not available to you for this kind", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        publication = Publication(
            id=uuid4(),
            fellowship_id=command.fellowship_id,
            kind=kind,
            author_user_id=caller.user_id,
            author_membership_id=caller.membership_id,
            author_display_name=caller.display_name,
            title=self._clean_optional_text(command.title),
            body=body,
            lesson_date=command.lesson_date,
            audience_scope=scope,
            audience_group_ids=command.audience_group_ids,
            prayer_outcome=PrayerOutcome.ONGOING if kind == PublicationKind.PRAYER else None,
            created_at=self._clock(),
        )
        await self._publication_repository.insert_publication(publication)
        return self._result(caller, publication, groups, has_prayed=False)

    @distributed_trace()
    async def edit(self, *, auth_user_id: UUID, command: EditPublicationCommand) -> PublicationResult:
        caller = await self._lock_and_require_member(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)
        publication, groups = await self._require_readable(caller, command.publication_id)
        if not is_author(caller, publication):
            raise ForbiddenException(detail="Only the author edits a publication", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        self._refuse_hidden(publication, "Hidden publications cannot be edited")
        self._refuse_archived(groups)
        self._refuse_lesson_date(publication.kind, command.lesson_date)
        if not can_edit_publication(caller, publication, groups):
            raise ForbiddenException(
                detail="You can no longer publish to this audience; withdraw it or publish anew", error_code=FellowshipErrorCode.PERMISSION_DENIED.value
            )
        await self._publication_repository.update_content(
            publication_id=publication.id,
            title=self._clean_optional_text(command.title),
            body=self._clean_body(command.body),
            lesson_date=command.lesson_date,
            edited_at=self._clock(),
        )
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
            return self._result(caller, publication, groups, has_prayed=True)
        self._refuse_hidden(publication)
        self._refuse_archived(groups)
        if publication.prayer_outcome == PrayerOutcome.ANSWERED:
            raise ConflictErrorException(detail="This Prayer request has been answered", error_code=FellowshipErrorCode.PRAYER_ANSWERED.value)
        if not can_pray(caller, publication, groups):
            raise ForbiddenException(detail="You cannot pray for this request", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)
        await self._publication_repository.add_prayer(publication_id=publication.id, user_id=caller.user_id)
        return await self._reread(caller, publication.id)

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
