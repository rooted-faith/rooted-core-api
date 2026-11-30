"""Notification categories, preference gates, and the destination/type contract (ROO-143)."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import FellowshipRole, NotificationCategory
from portal.domain.fellowship.entities import FellowshipMember, FellowshipNotificationPreference
from portal.domain.fellowship.notifications import (
    NOTIFICATION_TYPES,
    NotificationAudience,
    NotificationDestination,
    NotificationType,
    eligible_categories,
    notification_data,
    push_allowed,
)

FELLOWSHIP_ID = uuid4()
EVERYONE = [
    NotificationCategory.ANNOUNCEMENTS,
    NotificationCategory.SCHEDULE_CHANGES,
    NotificationCategory.COMMENTS,
    NotificationCategory.PRAYERS,
    NotificationCategory.GROUP_AND_ROLE_CHANGES,
]


def member(role: FellowshipRole, *, group_id=None) -> FellowshipMember:
    return FellowshipMember(
        membership_id=uuid4(), fellowship_id=FELLOWSHIP_ID, user_id=uuid4(), role=role, group_id=group_id, joined_at=datetime(2026, 11, 30, tzinfo=UTC)
    )


def test_every_category_starts_enabled_and_push_starts_unpaused() -> None:
    preference = FellowshipNotificationPreference.defaults(uuid4())

    assert preference.paused is False
    assert all(preference.is_enabled(category) for category in NotificationCategory)


@pytest.mark.parametrize(
    ("role", "group_id", "expected"),
    [
        (FellowshipRole.MEMBER, None, EVERYONE),
        (FellowshipRole.MEMBER, uuid4(), EVERYONE),
        (FellowshipRole.GROUP_LEADER, uuid4(), [*EVERYONE, NotificationCategory.CARE_REQUESTS]),
        (
            FellowshipRole.ADMIN,
            None,
            [*EVERYONE, NotificationCategory.APPLICATIONS, NotificationCategory.AWAITING_GROUP_LEADER, NotificationCategory.CARE_REQUESTS],
        ),
        (
            FellowshipRole.OWNER,
            None,
            [*EVERYONE, NotificationCategory.APPLICATIONS, NotificationCategory.AWAITING_GROUP_LEADER, NotificationCategory.CARE_REQUESTS],
        ),
    ],
)
def test_management_categories_follow_the_current_role(role, group_id, expected) -> None:
    assert eligible_categories(member(role, group_id=group_id)) == expected


def test_a_group_leader_role_without_a_group_carries_no_care_category() -> None:
    assert NotificationCategory.CARE_REQUESTS not in eligible_categories(member(FellowshipRole.GROUP_LEADER))


def test_push_needs_an_unpaused_enabled_category_the_role_is_eligible_for() -> None:
    admin = member(FellowshipRole.ADMIN)
    preference = FellowshipNotificationPreference.defaults(admin.membership_id)

    assert push_allowed(admin, preference, NotificationCategory.APPLICATIONS)
    assert not push_allowed(admin, preference.model_copy(update={"applications": False}), NotificationCategory.APPLICATIONS)
    assert not push_allowed(admin, preference.model_copy(update={"paused": True}), NotificationCategory.ANNOUNCEMENTS)
    assert not push_allowed(member(FellowshipRole.MEMBER), preference, NotificationCategory.APPLICATIONS)


def test_comments_and_prayers_switch_independently() -> None:
    author = member(FellowshipRole.MEMBER)
    preference = FellowshipNotificationPreference.defaults(author.membership_id).model_copy(update={"comments": False})

    assert not push_allowed(author, preference, NotificationCategory.COMMENTS)
    assert push_allowed(author, preference, NotificationCategory.PRAYERS)


def test_every_type_names_its_audience_and_destination_and_only_the_application_outcome_skips_preferences() -> None:
    assert set(NOTIFICATION_TYPES) == set(NotificationType)
    ungated = {item for item, spec in NOTIFICATION_TYPES.items() if spec.category is None}
    assert ungated == {NotificationType.APPLICATION_DECIDED}
    assert NOTIFICATION_TYPES[NotificationType.APPLICATION_DECIDED].audience == NotificationAudience.APPLICANT
    covered = {spec.category for spec in NOTIFICATION_TYPES.values()} - {None}
    assert covered == set(NotificationCategory)


def test_care_requests_go_to_care_managers_with_generic_copy_and_no_subject_in_the_payload() -> None:
    spec = NOTIFICATION_TYPES[NotificationType.CARE_REQUESTED]

    assert (spec.audience, spec.destination, spec.generic_copy) == (NotificationAudience.CARE_MANAGERS, NotificationDestination.CARE_RECORDS, True)
    assert [item for item, value in NOTIFICATION_TYPES.items() if value.generic_copy] == [NotificationType.CARE_REQUESTED]
    assert notification_data(NotificationType.CARE_REQUESTED, fellowship_id=FELLOWSHIP_ID) == {
        "type": "care.requested",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "care_records",
    }
    with pytest.raises(ValueError):
        notification_data(NotificationType.CARE_REQUESTED, fellowship_id=FELLOWSHIP_ID, group_id=uuid4())


def test_payload_carries_only_string_ids_the_destination_needs() -> None:
    publication_id, group_id = uuid4(), uuid4()

    assert notification_data(NotificationType.COMMENT_CREATED, fellowship_id=FELLOWSHIP_ID, publication_id=publication_id) == {
        "type": "comment.created",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "publication",
        "publicationId": str(publication_id),
    }
    assert notification_data(
        NotificationType.GATHERING_CANCELLED, fellowship_id=FELLOWSHIP_ID, publication_id=publication_id, occurrence_date=date(2026, 12, 6)
    ) == {
        "type": "gathering.cancelled",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "gathering",
        "publicationId": str(publication_id),
        "occurrenceDate": "2026-12-06",
    }
    assert notification_data(NotificationType.GROUP_AWAITING_LEADER, fellowship_id=FELLOWSHIP_ID, group_id=group_id)["groupId"] == str(group_id)
    with pytest.raises(ValueError):
        notification_data(NotificationType.COMMENT_CREATED, fellowship_id=FELLOWSHIP_ID)
    with pytest.raises(ValueError):
        notification_data(NotificationType.MEMBER_ROLE_CHANGED, fellowship_id=FELLOWSHIP_ID, publication_id=publication_id)
    with pytest.raises(ValueError):
        notification_data(NotificationType.COMMENT_CREATED, fellowship_id=FELLOWSHIP_ID, publication_id=publication_id, occurrence_date=date(2026, 12, 6))
