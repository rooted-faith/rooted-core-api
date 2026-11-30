"""
Map End user application results to API serializers.
"""

from portal.application.app.commands import UpdatePreferencesCommand
from portal.application.app.results import AccountDeletionImpactResult, PreferencesResult
from portal.serializers.apis.v1.user import (
    AccountDeletionImpactResponse,
    GroupAwaitingLeaderResponse,
    MemberPreferences,
    OwnedFellowshipResponse,
    RemovedContributionsResponse,
    RetainedContributionsResponse,
    UpdateMemberPreferences,
)


def update_preferences_to_command(serializer: UpdateMemberPreferences) -> UpdatePreferencesCommand:
    return UpdatePreferencesCommand.model_validate(serializer.model_dump(exclude_unset=True))


def preferences_result_to_api(result: PreferencesResult) -> MemberPreferences:
    return MemberPreferences.model_validate(result, from_attributes=True)


def account_deletion_impact_to_api(result: AccountDeletionImpactResult) -> AccountDeletionImpactResponse:
    counts = result.contributions
    return AccountDeletionImpactResponse(
        can_delete=result.can_delete,
        owned_fellowships=[OwnedFellowshipResponse.model_validate(item, from_attributes=True) for item in result.owned_fellowships],
        groups_awaiting_leader=[GroupAwaitingLeaderResponse.model_validate(item, from_attributes=True) for item in result.groups_awaiting_leader],
        removed=RemovedContributionsResponse(posts=counts.posts, shares=counts.shares, prayer_requests=counts.prayer_requests, comments=counts.comments),
        retained=RetainedContributionsResponse(announcements=counts.announcements, gatherings=counts.gatherings),
    )
