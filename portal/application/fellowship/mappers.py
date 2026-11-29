"""Map Fellowship serializers to commands and results to API models."""

from uuid import UUID

from portal.application.fellowship.commands import (
    AcceptCovenantCommand,
    CreateFellowshipCommand,
    IssueInvitationCommand,
    JoinByInvitationCommand,
    SetPrimaryFellowshipCommand,
)
from portal.application.fellowship.results import (
    AdmissionResult,
    ApplicationListResult,
    ApplicationResult,
    FellowshipListResult,
    FellowshipResult,
    InvitationListResult,
    InvitationPreviewResult,
    InvitationResult,
)
from portal.serializers.apis.v1.fellowship import CreateFellowshipRequest, FellowshipListResponse, FellowshipResponse, SetPrimaryFellowshipRequest
from portal.serializers.apis.v1.fellowship_admission import (
    AdmissionResponse,
    ApplicationListResponse,
    ApplicationResponse,
    InvitationListResponse,
    InvitationPreviewResponse,
    InvitationResponse,
    IssueInvitationRequest,
    JoinByInvitationRequest,
)


def create_fellowship_to_command(request: CreateFellowshipRequest) -> CreateFellowshipCommand:
    return CreateFellowshipCommand(name=request.name, discoverability=request.discoverability, covenant_accepted=request.covenant_accepted)


def set_primary_to_command(request: SetPrimaryFellowshipRequest) -> SetPrimaryFellowshipCommand:
    return SetPrimaryFellowshipCommand(fellowship_id=request.fellowship_id)


def accept_covenant_to_command(fellowship_id: UUID) -> AcceptCovenantCommand:
    return AcceptCovenantCommand(fellowship_id=fellowship_id)


def fellowship_result_to_api(result: FellowshipResult) -> FellowshipResponse:
    return FellowshipResponse.model_validate(result.model_dump())


def fellowship_list_to_api(result: FellowshipListResult) -> FellowshipListResponse:
    return FellowshipListResponse(items=[fellowship_result_to_api(item) for item in result.items], primary_fellowship_id=result.primary_fellowship_id)


def issue_invitation_to_command(fellowship_id: UUID, request: IssueInvitationRequest) -> IssueInvitationCommand:
    return IssueInvitationCommand(fellowship_id=fellowship_id, admission_policy=request.admission_policy, validity=request.validity)


def invitation_result_to_api(result: InvitationResult) -> InvitationResponse:
    return InvitationResponse.model_validate(result.model_dump())


def invitation_list_to_api(result: InvitationListResult) -> InvitationListResponse:
    return InvitationListResponse(items=[invitation_result_to_api(item) for item in result.items])


def invitation_preview_to_api(result: InvitationPreviewResult) -> InvitationPreviewResponse:
    return InvitationPreviewResponse.model_validate(result.model_dump())


def join_by_invitation_to_command(token: str, request: JoinByInvitationRequest) -> JoinByInvitationCommand:
    return JoinByInvitationCommand(token=token, covenant_accepted=request.covenant_accepted)


def application_result_to_api(result: ApplicationResult) -> ApplicationResponse:
    return ApplicationResponse.model_validate(result.model_dump())


def application_list_to_api(result: ApplicationListResult) -> ApplicationListResponse:
    return ApplicationListResponse(items=[application_result_to_api(item) for item in result.items])


def admission_result_to_api(result: AdmissionResult) -> AdmissionResponse:
    return AdmissionResponse(
        outcome=result.outcome.value,
        fellowship=None if result.fellowship is None else fellowship_result_to_api(result.fellowship),
        application=None if result.application is None else application_result_to_api(result.application),
    )
