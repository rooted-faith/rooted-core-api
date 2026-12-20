"""Create, read, and prefer Fellowships for authenticated End users."""

from datetime import UTC, datetime
from typing import Callable, Optional
from uuid import UUID, uuid4

from portal.application.fellowship.commands import (
    AcceptCovenantCommand,
    AdmitMemberCommand,
    CreateFellowshipCommand,
    SetPrimaryFellowshipCommand,
    UpdateFellowshipSettingsCommand,
)
from portal.application.fellowship.results import FellowshipCapacityResult, FellowshipListResult, FellowshipResult
from portal.application.fellowship.review_isolation import check_applicant, require_review_boundary
from portal.domain.app.ports import EndUserRepositoryPort
from portal.domain.fellowship.constants import (
    DEFAULT_FELLOWSHIP_MAX_ACTIVE_MEMBERS,
    DEFAULT_FELLOWSHIP_MAX_GROUP_MEMBERS,
    FELLOWSHIP_DESCRIPTION_MAX_LENGTH,
    FELLOWSHIP_MANAGER_ROLES,
    FELLOWSHIP_NAME_MAX_LENGTH,
    FellowshipDiscoverability,
    FellowshipErrorCode,
    FellowshipRole,
)
from portal.domain.fellowship.ports import FellowshipCapacitySettingsPort, FellowshipRepositoryPort, PrimaryFellowshipStorePort
from portal.exceptions.responses import (
    ApiBaseException,
    BadRequestException,
    ConflictErrorException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
)
from portal.libs.decorators.sentry_tracer import distributed_trace


async def read_fellowship_capacity(capacity_settings: FellowshipCapacitySettingsPort) -> FellowshipCapacityResult:
    """Read live Fellowship and Group capacity limits from system settings."""
    max_active = await capacity_settings.get_max_active_members()
    max_group = await capacity_settings.get_max_group_members()
    return FellowshipCapacityResult(
        max_active_members=max_active if max_active > 0 else DEFAULT_FELLOWSHIP_MAX_ACTIVE_MEMBERS,
        max_group_members=max_group if max_group > 0 else DEFAULT_FELLOWSHIP_MAX_GROUP_MEMBERS,
    )


class FellowshipService:
    """Fellowship create/read/Primary preference and capacity-gated admission."""

    def __init__(
        self,
        end_user_repository: EndUserRepositoryPort,
        fellowship_repository: FellowshipRepositoryPort,
        capacity_settings: FellowshipCapacitySettingsPort,
        primary_fellowship_store: PrimaryFellowshipStorePort,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._end_user_repository = end_user_repository
        self._fellowship_repository = fellowship_repository
        self._capacity_settings = capacity_settings
        self._primary_fellowship_store = primary_fellowship_store
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _require_end_user(self, auth_user_id: UUID):
        end_user = await self._end_user_repository.get_by_auth_user_id(auth_user_id)
        if end_user is None:
            raise UnauthorizedException(detail="This credential has no End user")
        return end_user

    @staticmethod
    def _parse_discoverability(value: str) -> FellowshipDiscoverability:
        try:
            return FellowshipDiscoverability(value)
        except ValueError as exc:
            raise BadRequestException(detail="discoverability must be public or private", error_code=FellowshipErrorCode.INVALID_DISCOVERABILITY.value) from exc

    @staticmethod
    def _normalize_name(value: Optional[str]) -> str:
        if value is None:
            raise ApiBaseException(status_code=422, detail="name must be 1–30 characters after trimming")
        stripped = value.strip()
        if not stripped or len(stripped) > FELLOWSHIP_NAME_MAX_LENGTH:
            raise ApiBaseException(status_code=422, detail="name must be 1–30 characters after trimming")
        return stripped

    @staticmethod
    def _normalize_description(value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        if len(stripped) > FELLOWSHIP_DESCRIPTION_MAX_LENGTH:
            raise ApiBaseException(status_code=422, detail=f"description must be at most {FELLOWSHIP_DESCRIPTION_MAX_LENGTH} characters")
        return stripped or None

    @distributed_trace()
    async def create_fellowship(self, *, auth_user_id: UUID, command: CreateFellowshipCommand) -> FellowshipResult:
        end_user = await self._require_end_user(auth_user_id)
        require_review_boundary(auth_user_id)
        if command.covenant_accepted is not True:
            raise BadRequestException(
                detail="Creating a Fellowship requires explicit Covenant acceptance", error_code=FellowshipErrorCode.COVENANT_REQUIRED.value
            )
        name = self._normalize_name(command.name)
        description = self._normalize_description(command.description)
        discoverability = self._parse_discoverability(command.discoverability)
        fellowship_id = uuid4()
        membership_id = uuid4()
        accepted_at = self._clock()
        await self._fellowship_repository.insert_fellowship(
            {"id": fellowship_id, "name": name, "description": description, "discoverability": discoverability.value}
        )
        await self._fellowship_repository.insert_membership(
            {
                "id": membership_id,
                "fellowship_id": fellowship_id,
                "user_id": end_user.id,
                "role": FellowshipRole.OWNER.value,
                "covenant_accepted_at": accepted_at,
            }
        )
        primary_id = await self._primary_fellowship_store.get_primary_fellowship_id(end_user.id)
        capacity = await read_fellowship_capacity(self._capacity_settings)
        return FellowshipResult(
            id=fellowship_id,
            name=name,
            description=description,
            discoverability=discoverability,
            role=FellowshipRole.OWNER,
            covenant_accepted_at=accepted_at,
            is_primary=primary_id is not None and fellowship_id == primary_id,
            active_member_count=1,
            operating_group_count=0,
            capacity=capacity,
            my_group=None,
        )

    @distributed_trace()
    async def update_fellowship_settings(self, *, auth_user_id: UUID, command: UpdateFellowshipSettingsCommand) -> FellowshipResult:
        """Owner/Admin update of name, description, and discoverability. Does not touch publications."""
        end_user = await self._require_end_user(auth_user_id)
        if not await self._fellowship_repository.lock_fellowship(command.fellowship_id):
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        membership = await self._fellowship_repository.get_membership(fellowship_id=command.fellowship_id, user_id=end_user.id)
        if membership is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        if membership.role not in FELLOWSHIP_MANAGER_ROLES:
            raise ForbiddenException(detail="Only Owners and Admins can change Fellowship settings", error_code=FellowshipErrorCode.PERMISSION_DENIED.value)

        values: dict = {}
        if "name" in command.fields_set:
            values["name"] = self._normalize_name(command.name)
        if "description" in command.fields_set:
            values["description"] = self._normalize_description(command.description)
        if "discoverability" in command.fields_set:
            if command.discoverability is None:
                raise BadRequestException(detail="discoverability must be public or private", error_code=FellowshipErrorCode.INVALID_DISCOVERABILITY.value)
            values["discoverability"] = self._parse_discoverability(command.discoverability).value

        if values:
            await self._fellowship_repository.update_fellowship(command.fellowship_id, values)

        return await self.get_fellowship(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)

    @distributed_trace()
    async def list_fellowships(self, *, auth_user_id: UUID) -> FellowshipListResult:
        end_user = await self._require_end_user(auth_user_id)
        primary_id = await self._primary_fellowship_store.get_primary_fellowship_id(end_user.id)
        capacity = await read_fellowship_capacity(self._capacity_settings)
        rows = await self._fellowship_repository.list_for_user(end_user.id)
        items = [FellowshipResult.from_summary(row, capacity=capacity, primary_fellowship_id=primary_id) for row in rows]
        return FellowshipListResult(items=items, primary_fellowship_id=primary_id)

    @distributed_trace()
    async def get_fellowship(self, *, auth_user_id: UUID, fellowship_id: UUID) -> FellowshipResult:
        end_user = await self._require_end_user(auth_user_id)
        summary = await self._fellowship_repository.get_membership_summary(fellowship_id=fellowship_id, user_id=end_user.id)
        if summary is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        primary_id = await self._primary_fellowship_store.get_primary_fellowship_id(end_user.id)
        capacity = await read_fellowship_capacity(self._capacity_settings)
        return FellowshipResult.from_summary(summary, capacity=capacity, primary_fellowship_id=primary_id)

    @distributed_trace()
    async def accept_covenant(self, *, auth_user_id: UUID, command: AcceptCovenantCommand) -> FellowshipResult:
        end_user = await self._require_end_user(auth_user_id)
        membership = await self._fellowship_repository.accept_covenant(fellowship_id=command.fellowship_id, user_id=end_user.id, accepted_at=self._clock())
        if membership is None:
            raise ForbiddenException(detail="Fellowship is not accessible", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        return await self.get_fellowship(auth_user_id=auth_user_id, fellowship_id=command.fellowship_id)

    @distributed_trace()
    async def set_primary_fellowship(self, *, auth_user_id: UUID, command: SetPrimaryFellowshipCommand) -> FellowshipListResult:
        end_user = await self._require_end_user(auth_user_id)
        if command.fellowship_id is not None:
            # Same lock as departure and removal, which clear the preference: a choice racing them cannot outlive the membership.
            locked = await self._fellowship_repository.lock_fellowship(command.fellowship_id)
            membership = await self._fellowship_repository.get_membership(fellowship_id=command.fellowship_id, user_id=end_user.id)
            if not locked or membership is None:
                raise ForbiddenException(detail="Primary Fellowship requires an accessible membership", error_code=FellowshipErrorCode.NOT_MEMBER.value)
        await self._primary_fellowship_store.set_primary_fellowship_id(end_user.id, command.fellowship_id)
        return await self.list_fellowships(auth_user_id=auth_user_id)

    @distributed_trace()
    async def admit_member(self, *, command: AdmitMemberCommand) -> FellowshipResult:
        """Admit a member with atomic capacity enforcement (used by invitation flows)."""
        fellowship = await self._fellowship_repository.get_by_id(command.fellowship_id)
        if fellowship is None:
            raise NotFoundException(detail="Fellowship not found", error_code=FellowshipErrorCode.NOT_FOUND.value)
        await check_applicant(self._end_user_repository, command.user_id, command.fellowship_id)
        existing = await self._fellowship_repository.get_membership(fellowship_id=command.fellowship_id, user_id=command.user_id)
        if existing is not None:
            raise ConflictErrorException(detail="Already a member of this Fellowship", error_code=FellowshipErrorCode.ALREADY_MEMBER.value)
        try:
            role = FellowshipRole(command.role)
        except ValueError as exc:
            raise BadRequestException(detail="Invalid Fellowship role") from exc
        if role == FellowshipRole.OWNER:
            raise BadRequestException(detail="Admission cannot create a second Owner")
        capacity = await read_fellowship_capacity(self._capacity_settings)
        covenant_accepted_at = self._clock() if command.covenant_accepted else None
        admitted = await self._fellowship_repository.admit_member_atomically(
            fellowship_id=command.fellowship_id,
            user_id=command.user_id,
            role=role.value,
            max_active_members=capacity.max_active_members,
            covenant_accepted_at=covenant_accepted_at,
            membership_id=uuid4(),
        )
        if not admitted:
            raise ConflictErrorException(detail="Fellowship is at capacity", error_code=FellowshipErrorCode.FULL.value)
        summary = await self._fellowship_repository.get_membership_summary(fellowship_id=command.fellowship_id, user_id=command.user_id)
        assert summary is not None
        return FellowshipResult.from_summary(summary, capacity=capacity)
