"""Map Fellowship serializers to commands and results to API models."""

from typing import Optional
from uuid import UUID

from portal.application.fellowship.commands import (
    AcceptCovenantCommand,
    AddCommentCommand,
    AssignGroupMemberCommand,
    ChangeMemberRoleCommand,
    CreateFellowshipCommand,
    CreateGroupCommand,
    EditPublicationCommand,
    GatheringCommand,
    GatheringCoordinatesCommand,
    GatheringDestinationCommand,
    IssueInvitationCommand,
    JoinByInvitationCommand,
    OccurrenceChangeCommand,
    OccurrenceListQuery,
    PublishCommand,
    ReportListQuery,
    ReportPublicationCommand,
    ReviewReportCommand,
    RsvpCommand,
    RuleChangeCommand,
    SetPrimaryFellowshipCommand,
    TransferGroupMemberCommand,
    TransferOwnershipCommand,
    UpdateCareTrackingCommand,
    UpdateFellowshipSettingsCommand,
    UpdateNotificationPreferencesCommand,
    UpdatePrayerOutcomeCommand,
)
from portal.application.fellowship.results import (
    AdmissionResult,
    ApplicationListResult,
    ApplicationResult,
    AudienceOptionsResult,
    CareRecordListResult,
    CareRecordResult,
    CareRequestResult,
    CommentPageResult,
    CommentResult,
    FellowshipListResult,
    FellowshipResult,
    GatheringChangePreviewResult,
    GroupDetailResult,
    GroupListResult,
    InvitationListResult,
    InvitationPreviewResult,
    InvitationResult,
    MemberListResult,
    MemberResult,
    MyApplicationListResult,
    MyCareRequestResult,
    MyFellowshipStatusResult,
    NotificationPreferencesResult,
    OccurrenceListResult,
    OwnershipTransferResult,
    PublicationPageResult,
    PublicationResult,
    PublicPublicationPageResult,
    PublicPublicationResult,
    ReentryRestrictionListResult,
    ReportDetailResult,
    ReportPageResult,
    ReportReceiptResult,
)
from portal.serializers.admin.v1.fellowship_report import (
    AdminFellowshipReportDetail,
    AdminFellowshipReportPages,
    AdminFellowshipReportQuery,
    AdminFellowshipReportReview,
)
from portal.serializers.apis.v1.fellowship import (
    CreateFellowshipRequest,
    FellowshipListResponse,
    FellowshipResponse,
    SetPrimaryFellowshipRequest,
    UpdateFellowshipSettingsRequest,
)
from portal.serializers.apis.v1.fellowship_admission import (
    AdmissionResponse,
    ApplicationListResponse,
    ApplicationResponse,
    InvitationListResponse,
    InvitationPreviewResponse,
    InvitationResponse,
    IssueInvitationRequest,
    JoinByInvitationRequest,
    MyApplicationListResponse,
    MyApplicationResponse,
    MyFellowshipStatusResponse,
)
from portal.serializers.apis.v1.fellowship_care import (
    CareRecordListResponse,
    CareRecordResponse,
    CareRequestResponse,
    MyCareRequestResponse,
    UpdateCareTrackingRequest,
)
from portal.serializers.apis.v1.fellowship_departure import ReentryRestrictionListResponse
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
from portal.serializers.apis.v1.fellowship_notification_preferences import NotificationPreferencesResponse, UpdateNotificationPreferencesRequest
from portal.serializers.apis.v1.fellowship_publications import (
    AddCommentRequest,
    AudienceOptionsResponse,
    CommentPageResponse,
    CommentResponse,
    EditPublicationRequest,
    GatheringChangePreviewResponse,
    GatheringRequest,
    OccurrenceChangeRequest,
    OccurrenceListResponse,
    PublicationPageResponse,
    PublicationResponse,
    PublicPublicationPageResponse,
    PublicPublicationResponse,
    PublishRequest,
    RsvpRequest,
    RuleChangeRequest,
    UpdatePrayerOutcomeRequest,
)
from portal.serializers.apis.v1.fellowship_reports import ReportPublicationRequest, ReportReceiptResponse


def create_fellowship_to_command(request: CreateFellowshipRequest) -> CreateFellowshipCommand:
    return CreateFellowshipCommand(
        name=request.name, description=request.description, discoverability=request.discoverability, covenant_accepted=request.covenant_accepted
    )


def update_fellowship_settings_to_command(fellowship_id: UUID, request: UpdateFellowshipSettingsRequest) -> UpdateFellowshipSettingsCommand:
    return UpdateFellowshipSettingsCommand(
        fellowship_id=fellowship_id,
        name=request.name,
        description=request.description,
        discoverability=request.discoverability,
        fields_set=frozenset(request.model_fields_set),
    )


def set_primary_to_command(request: SetPrimaryFellowshipRequest) -> SetPrimaryFellowshipCommand:
    return SetPrimaryFellowshipCommand(fellowship_id=request.fellowship_id)


def accept_covenant_to_command(fellowship_id: UUID) -> AcceptCovenantCommand:
    return AcceptCovenantCommand(fellowship_id=fellowship_id)


def fellowship_result_to_api(result: FellowshipResult) -> FellowshipResponse:
    return FellowshipResponse.model_validate(result.model_dump())


def fellowship_list_to_api(result: FellowshipListResult) -> FellowshipListResponse:
    return FellowshipListResponse(items=[fellowship_result_to_api(item) for item in result.items], primary_fellowship_id=result.primary_fellowship_id)


def issue_invitation_to_command(fellowship_id: UUID, request: IssueInvitationRequest) -> IssueInvitationCommand:
    return IssueInvitationCommand(fellowship_id=fellowship_id, admission_policy=request.admission_policy, validity=request.validity, name=request.name)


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


def my_application_list_to_api(result: MyApplicationListResult) -> MyApplicationListResponse:
    return MyApplicationListResponse(items=[MyApplicationResponse.model_validate(item.model_dump()) for item in result.items])


def my_fellowship_status_to_api(result: MyFellowshipStatusResult) -> MyFellowshipStatusResponse:
    return MyFellowshipStatusResponse(fellowship_id=result.fellowship_id, status=result.status.value, application_id=result.application_id)


def admission_result_to_api(result: AdmissionResult) -> AdmissionResponse:
    return AdmissionResponse(
        outcome=result.outcome.value,
        fellowship=None if result.fellowship is None else fellowship_result_to_api(result.fellowship),
        application=None if result.application is None else application_result_to_api(result.application),
    )


def create_group_to_command(fellowship_id: UUID, request: CreateGroupRequest) -> CreateGroupCommand:
    return CreateGroupCommand(fellowship_id=fellowship_id, name=request.name, leader_user_id=request.leader_user_id)


def assign_group_member_to_command(fellowship_id: UUID, group_id: UUID, request: AssignGroupMemberRequest) -> AssignGroupMemberCommand:
    return AssignGroupMemberCommand(fellowship_id=fellowship_id, group_id=group_id, user_id=request.user_id)


def change_member_role_to_command(fellowship_id: UUID, user_id: UUID, request: ChangeMemberRoleRequest) -> ChangeMemberRoleCommand:
    return ChangeMemberRoleCommand(fellowship_id=fellowship_id, user_id=user_id, role=request.role)


def transfer_ownership_to_command(fellowship_id: UUID, request: TransferOwnershipRequest) -> TransferOwnershipCommand:
    return TransferOwnershipCommand(fellowship_id=fellowship_id, new_owner_user_id=request.new_owner_user_id)


def member_result_to_api(result: MemberResult) -> MemberResponse:
    return MemberResponse.model_validate(result.model_dump())


def member_list_to_api(result: MemberListResult) -> MemberListResponse:
    return MemberListResponse(items=[member_result_to_api(item) for item in result.items], visible_scope=result.visible_scope.value)


def group_list_to_api(result: GroupListResult) -> GroupListResponse:
    return GroupListResponse.model_validate(result.model_dump())


def group_detail_to_api(result: GroupDetailResult) -> GroupDetailResponse:
    return GroupDetailResponse.model_validate(result.model_dump())


def ownership_transfer_to_api(result: OwnershipTransferResult) -> OwnershipTransferResponse:
    return OwnershipTransferResponse(previous_owner=member_result_to_api(result.previous_owner), owner=member_result_to_api(result.owner))


def transfer_group_member_to_command(fellowship_id: UUID, user_id: UUID, request: TransferGroupMemberRequest) -> TransferGroupMemberCommand:
    return TransferGroupMemberCommand(fellowship_id=fellowship_id, user_id=user_id, group_id=request.group_id)


def reentry_restriction_list_to_api(result: ReentryRestrictionListResult) -> ReentryRestrictionListResponse:
    return ReentryRestrictionListResponse.model_validate(result.model_dump())


def _destination_to_command(request) -> Optional[GatheringDestinationCommand]:
    if request is None:
        return None
    coordinates = request.coordinates
    return GatheringDestinationCommand(
        mode=request.mode,
        name=request.name,
        address=request.address,
        map_url=request.map_url,
        coordinates=None if coordinates is None else GatheringCoordinatesCommand(latitude=coordinates.latitude, longitude=coordinates.longitude),
    )


def _gathering_to_command(request: Optional[GatheringRequest]) -> Optional[GatheringCommand]:
    if request is None:
        return None
    destination = _destination_to_command(request.destination)
    return GatheringCommand(
        schedule=request.schedule,
        time_zone=request.time_zone,
        weekday=request.weekday,
        start_date=request.start_date,
        start_time=request.start_time,
        format=request.format,
        destination=destination,
        online_url=None if request.online is None else request.online.url,
    )


def publish_to_command(fellowship_id: UUID, request: PublishRequest) -> PublishCommand:
    return PublishCommand(
        fellowship_id=fellowship_id,
        kind=request.kind,
        title=request.title,
        body=request.body,
        lesson_date=request.lesson_date,
        audience_scope=request.audience.scope,
        audience_group_ids=request.audience.group_ids,
        visibility=request.visibility,
        gathering=_gathering_to_command(request.gathering),
    )


def edit_publication_to_command(fellowship_id: UUID, publication_id: UUID, request: EditPublicationRequest) -> EditPublicationCommand:
    return EditPublicationCommand(
        fellowship_id=fellowship_id,
        publication_id=publication_id,
        title=request.title,
        body=request.body,
        lesson_date=request.lesson_date,
        gathering=_gathering_to_command(request.gathering),
    )


def rsvp_to_command(fellowship_id: UUID, publication_id: UUID, request: RsvpRequest) -> RsvpCommand:
    return RsvpCommand(fellowship_id=fellowship_id, publication_id=publication_id, answer=request.answer)


def occurrence_list_to_query(fellowship_id: UUID, publication_id: UUID, *, after=None, limit: int) -> OccurrenceListQuery:
    return OccurrenceListQuery(fellowship_id=fellowship_id, publication_id=publication_id, after=after, limit=limit)


def occurrence_change_to_command(fellowship_id: UUID, publication_id: UUID, request: OccurrenceChangeRequest) -> OccurrenceChangeCommand:
    return OccurrenceChangeCommand(
        fellowship_id=fellowship_id,
        publication_id=publication_id,
        original_date=request.original_date,
        action=request.action,
        start_date=request.start_date,
        start_time=request.start_time,
        format=request.format,
        destination=_destination_to_command(request.destination),
        online_url=None if request.online is None else request.online.url,
    )


def rule_change_to_command(fellowship_id: UUID, publication_id: UUID, request: RuleChangeRequest) -> RuleChangeCommand:
    return RuleChangeCommand(
        fellowship_id=fellowship_id,
        publication_id=publication_id,
        effective_from=request.effective_from,
        time_zone=request.time_zone,
        weekday=request.weekday,
        start_time=request.start_time,
        format=request.format,
        destination=_destination_to_command(request.destination),
        online_url=None if request.online is None else request.online.url,
        preview_weeks=request.preview_weeks,
    )


def occurrence_list_to_api(result: OccurrenceListResult) -> OccurrenceListResponse:
    return OccurrenceListResponse.model_validate(result.model_dump())


def gathering_change_preview_to_api(result: GatheringChangePreviewResult) -> GatheringChangePreviewResponse:
    return GatheringChangePreviewResponse.model_validate(result.model_dump())


def publication_to_api(result: PublicationResult) -> PublicationResponse:
    return PublicationResponse.model_validate(result.model_dump())


def publication_page_to_api(result: PublicationPageResult) -> PublicationPageResponse:
    return PublicationPageResponse.model_validate(result.model_dump())


def audience_options_to_api(result: AudienceOptionsResult) -> AudienceOptionsResponse:
    return AudienceOptionsResponse.model_validate(result.model_dump())


def public_publication_to_api(result: PublicPublicationResult) -> PublicPublicationResponse:
    return PublicPublicationResponse.model_validate(result.model_dump())


def public_publication_page_to_api(result: PublicPublicationPageResult) -> PublicPublicationPageResponse:
    return PublicPublicationPageResponse.model_validate(result.model_dump())


def update_care_tracking_to_command(fellowship_id: UUID, user_id: UUID, request: UpdateCareTrackingRequest) -> UpdateCareTrackingCommand:
    return UpdateCareTrackingCommand(fellowship_id=fellowship_id, user_id=user_id, status=request.status)


def care_request_to_api(result: CareRequestResult) -> CareRequestResponse:
    return CareRequestResponse.model_validate(result.model_dump())


def my_care_request_to_api(result: MyCareRequestResult) -> MyCareRequestResponse:
    return MyCareRequestResponse.model_validate(result.model_dump())


def care_record_to_api(result: CareRecordResult) -> CareRecordResponse:
    return CareRecordResponse.model_validate(result.model_dump())


def care_record_list_to_api(result: CareRecordListResult) -> CareRecordListResponse:
    return CareRecordListResponse.model_validate(result.model_dump())


def update_notification_preferences_to_command(fellowship_id: UUID, request: UpdateNotificationPreferencesRequest) -> UpdateNotificationPreferencesCommand:
    return UpdateNotificationPreferencesCommand(fellowship_id=fellowship_id, paused=request.paused, categories=request.categories)


def notification_preferences_to_api(result: NotificationPreferencesResult) -> NotificationPreferencesResponse:
    return NotificationPreferencesResponse.model_validate(result.model_dump())


def prayer_outcome_to_command(fellowship_id: UUID, publication_id: UUID, request: UpdatePrayerOutcomeRequest) -> UpdatePrayerOutcomeCommand:
    return UpdatePrayerOutcomeCommand(fellowship_id=fellowship_id, publication_id=publication_id, outcome=request.outcome, answer_note=request.answer_note)


def add_comment_to_command(fellowship_id: UUID, publication_id: UUID, request: AddCommentRequest) -> AddCommentCommand:
    return AddCommentCommand(fellowship_id=fellowship_id, publication_id=publication_id, body=request.body)


def comment_to_api(result: CommentResult) -> CommentResponse:
    return CommentResponse.model_validate(result.model_dump())


def comment_page_to_api(result: CommentPageResult) -> CommentPageResponse:
    return CommentPageResponse.model_validate(result.model_dump())


def report_publication_to_command(fellowship_id: UUID, publication_id: UUID, request: ReportPublicationRequest) -> ReportPublicationCommand:
    return ReportPublicationCommand(fellowship_id=fellowship_id, publication_id=publication_id, reason=request.reason, details=request.details)


def report_receipt_to_api(result: ReportReceiptResult) -> ReportReceiptResponse:
    return ReportReceiptResponse.model_validate(result.model_dump())


def report_query_to_command(query: AdminFellowshipReportQuery) -> ReportListQuery:
    return ReportListQuery(status=query.status, page=query.page, page_size=query.page_size)


def report_review_to_command(report_id: UUID, request: AdminFellowshipReportReview) -> ReviewReportCommand:
    return ReviewReportCommand(report_id=report_id, decision=request.decision, note=request.note)


def report_page_to_api(result: ReportPageResult) -> AdminFellowshipReportPages:
    return AdminFellowshipReportPages.model_validate(result.model_dump())


def report_detail_to_api(result: ReportDetailResult) -> AdminFellowshipReportDetail:
    return AdminFellowshipReportDetail.model_validate(result.model_dump())
