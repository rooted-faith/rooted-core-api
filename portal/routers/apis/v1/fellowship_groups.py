"""Member and Group administration, Fellowship roles, and ownership transfer (ADR 0017 / ROO-127, ROO-129).

Mounted under `/fellowships`. Any member reads the Member and Group lists; Owners and Admins
manage Groups, Group transfer/archive, and Group Leaders; only the Owner appoints/removes Admins and transfers ownership.
"""

from typing import Optional
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import Depends, Query

from portal.application.fellowship.commands import MemberFilter
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.mappers import (
    assign_group_member_to_command,
    change_member_role_to_command,
    create_group_to_command,
    group_detail_to_api,
    group_list_to_api,
    member_list_to_api,
    member_result_to_api,
    ownership_transfer_to_api,
    transfer_group_member_to_command,
    transfer_ownership_to_command,
)
from portal.container import Container
from portal.exceptions.responses import UnauthorizedException
from portal.libs.contexts.user_context import get_user_context
from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
from portal.routers.auth_router import AuthRouter
from portal.serializers.apis.v1.fellowship_groups import (
    AssignGroupMemberRequest,
    ChangeMemberRoleRequest,
    CreateGroupRequest,
    GroupDetailResponse,
    GroupListResponse,
    MemberListResponse,
    MemberResponse,
    OwnershipTransferResponse,
    TransferGroupMemberRequest,
    TransferOwnershipRequest,
)

router: AuthRouter = AuthRouter()


def _auth_user_id():
    user_context = get_user_context()
    if user_context is None:
        raise UnauthorizedException(detail="Authentication required")
    return user_context.user_id


@router.get(
    "/{fellowship_id}/members",
    response_model=MemberListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_members",
    summary="List Fellowship members with filters",
)
@inject
async def list_members(
    fellowship_id: UUID,
    name: Optional[str] = Query(default=None, description="Case-insensitive display-name substring"),
    role: Optional[str] = Query(default=None, description="owner | admin | group_leader (anyone leading a Group) | member"),
    group_id: Optional[UUID] = Query(default=None, description="Only members of this Group"),
    unassigned: Optional[bool] = Query(default=None, description="true: no Group; false: in a Group"),
    group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service]),
) -> MemberListResponse:
    member_filter = MemberFilter(name=name, role=role, group_id=group_id, unassigned=unassigned)
    result = await group_service.list_members(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, member_filter=member_filter)
    return member_list_to_api(result)


@router.put(
    "/{fellowship_id}/members/{user_id}/role",
    response_model=MemberResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="change_fellowship_member_role",
    summary="Change another member's role (Admin changes: Owner only)",
)
@inject
async def change_member_role(
    fellowship_id: UUID,
    user_id: UUID,
    request: ChangeMemberRoleRequest,
    group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service]),
) -> MemberResponse:
    result = await group_service.change_role(auth_user_id=_auth_user_id(), command=change_member_role_to_command(fellowship_id, user_id, request))
    return member_result_to_api(result)


@router.post(
    "/{fellowship_id}/ownership-transfer",
    response_model=OwnershipTransferResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="transfer_fellowship_ownership",
    summary="Transfer ownership (Owner only)",
)
@inject
async def transfer_ownership(
    fellowship_id: UUID, request: TransferOwnershipRequest, group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service])
) -> OwnershipTransferResponse:
    result = await group_service.transfer_ownership(auth_user_id=_auth_user_id(), command=transfer_ownership_to_command(fellowship_id, request))
    return ownership_transfer_to_api(result)


@router.get(
    "/{fellowship_id}/groups",
    response_model=GroupListResponse,
    response_model_by_alias=True,
    operation_id="list_fellowship_groups",
    summary="List Groups with filters",
)
@inject
async def list_groups(
    fellowship_id: UUID,
    name: Optional[str] = Query(default=None, description="Case-insensitive Group-name substring"),
    status: Optional[str] = Query(default="active", description="active (default) | archived | all"),
    group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service]),
) -> GroupListResponse:
    result = await group_service.list_groups(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, name=name, status=status)
    return group_list_to_api(result)


@router.post(
    "/{fellowship_id}/groups",
    response_model=GroupDetailResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="create_fellowship_group",
    summary="Create Group with its first Group Leader (Owner/Admin)",
)
@inject
async def create_group(
    fellowship_id: UUID, request: CreateGroupRequest, group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service])
) -> GroupDetailResponse:
    result = await group_service.create_group(auth_user_id=_auth_user_id(), command=create_group_to_command(fellowship_id, request))
    return group_detail_to_api(result)


@router.get(
    "/{fellowship_id}/groups/{group_id}",
    response_model=GroupDetailResponse,
    response_model_by_alias=True,
    operation_id="get_fellowship_group",
    summary="Get Group with its members",
)
@inject
async def get_group(
    fellowship_id: UUID, group_id: UUID, group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service])
) -> GroupDetailResponse:
    return group_detail_to_api(await group_service.get_group(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, group_id=group_id))


@router.post(
    "/{fellowship_id}/groups/{group_id}/members",
    response_model=MemberResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="assign_fellowship_group_member",
    summary="Assign an Unassigned Member to a Group (Owner/Admin)",
)
@inject
async def assign_group_member(
    fellowship_id: UUID,
    group_id: UUID,
    request: AssignGroupMemberRequest,
    group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service]),
) -> MemberResponse:
    result = await group_service.assign_member(auth_user_id=_auth_user_id(), command=assign_group_member_to_command(fellowship_id, group_id, request))
    return member_result_to_api(result)


@router.put(
    "/{fellowship_id}/members/{user_id}/group",
    response_model=MemberResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="transfer_fellowship_group_member",
    summary="Move a member to another Group or out of Groups (Owner/Admin)",
)
@inject
async def transfer_group_member(
    fellowship_id: UUID,
    user_id: UUID,
    request: TransferGroupMemberRequest,
    group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service]),
) -> MemberResponse:
    result = await group_service.transfer_member(auth_user_id=_auth_user_id(), command=transfer_group_member_to_command(fellowship_id, user_id, request))
    return member_result_to_api(result)


@router.post(
    "/{fellowship_id}/groups/{group_id}/archive",
    response_model=GroupDetailResponse,
    response_model_by_alias=True,
    dependencies=[*WRITE_RATE_LIMITERS],
    operation_id="archive_fellowship_group",
    summary="Archive a Group; remaining members become Unassigned (Owner/Admin)",
)
@inject
async def archive_group(
    fellowship_id: UUID, group_id: UUID, group_service: FellowshipGroupService = Depends(Provide[Container.fellowship_group_service])
) -> GroupDetailResponse:
    result = await group_service.archive_group(auth_user_id=_auth_user_id(), fellowship_id=fellowship_id, group_id=group_id)
    return group_detail_to_api(result)
