"""Mappers between Private Journal API serializers and application commands/results."""

from portal.application.journal.commands import (
    AddPrayerFollowupCommand,
    ChangePrayerStatusCommand,
    CreateDiaryCommand,
    CreatePersonalPrayerCommand,
    UpdateDiaryCommand,
    UpdatePrayerFollowupCommand,
)
from portal.application.journal.results import (
    DiaryPageResult,
    DiaryResult,
    JourneyReviewResult,
    PersonalPrayerPageResult,
    PersonalPrayerResult,
    PrayerEventResult,
    TimelineDatesResult,
    TimelinePageResult,
    TimelineRecordResult,
)
from portal.serializers.apis.v1.journal import (
    ChangePrayerStatusRequest,
    CreateDiaryRequest,
    CreatePersonalPrayerRequest,
    DiaryPageResponse,
    DiaryResponse,
    JourneyReviewResponse,
    PersonalPrayerPageResponse,
    PersonalPrayerResponse,
    PrayerEventResponse,
    PrayerFollowupRequest,
    TimelineDatesResponse,
    TimelinePageResponse,
    TimelineRecordResponse,
    UpdateDiaryRequest,
)


def create_diary_to_command(request: CreateDiaryRequest) -> CreateDiaryCommand:
    return CreateDiaryCommand(title=request.title, body=request.body, date=request.date)


def update_diary_to_command(request: UpdateDiaryRequest) -> UpdateDiaryCommand:
    return UpdateDiaryCommand(title=request.title, body=request.body, date=request.date, fields_set=frozenset(request.model_fields_set))


def diary_to_api(result: DiaryResult) -> DiaryResponse:
    return DiaryResponse(id=result.id, date=result.date, title=result.title, body=result.body, created_at=result.created_at, updated_at=result.updated_at)


def diary_page_to_api(result: DiaryPageResult) -> DiaryPageResponse:
    return DiaryPageResponse(
        items=[diary_to_api(item) for item in result.items], page=result.page, page_size=result.page_size, total=result.total, total_pages=result.total_pages
    )


def timeline_record_to_api(result: TimelineRecordResult) -> TimelineRecordResponse:
    return TimelineRecordResponse.model_validate(result.model_dump())


def timeline_page_to_api(result: TimelinePageResult) -> TimelinePageResponse:
    return TimelinePageResponse(
        items=[timeline_record_to_api(item) for item in result.items],
        page=result.page,
        page_size=result.page_size,
        total=result.total,
        total_pages=result.total_pages,
    )


def timeline_dates_to_api(result: TimelineDatesResult) -> TimelineDatesResponse:
    return TimelineDatesResponse(from_date=result.from_date, to_date=result.to_date, dates=result.dates)


def create_prayer_to_command(request: CreatePersonalPrayerRequest) -> CreatePersonalPrayerCommand:
    return CreatePersonalPrayerCommand(title=request.title, body=request.body)


def add_followup_to_command(request: PrayerFollowupRequest) -> AddPrayerFollowupCommand:
    return AddPrayerFollowupCommand(body=request.body)


def update_followup_to_command(request: PrayerFollowupRequest) -> UpdatePrayerFollowupCommand:
    return UpdatePrayerFollowupCommand(body=request.body)


def change_prayer_status_to_command(request: ChangePrayerStatusRequest) -> ChangePrayerStatusCommand:
    return ChangePrayerStatusCommand(status=request.status, body=request.body)


def prayer_event_to_api(result: PrayerEventResult) -> PrayerEventResponse:
    return PrayerEventResponse.model_validate(result.model_dump())


def prayer_to_api(result: PersonalPrayerResult) -> PersonalPrayerResponse:
    return PersonalPrayerResponse.model_validate(result.model_dump())


def prayer_page_to_api(result: PersonalPrayerPageResult) -> PersonalPrayerPageResponse:
    return PersonalPrayerPageResponse.model_validate(result.model_dump())


def journey_review_to_api(result: JourneyReviewResult) -> JourneyReviewResponse:
    return JourneyReviewResponse.model_validate(result.model_dump())
