"""Notification categories, preference gates, and the destination/type contract (ROO-143)."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import AudienceScope, FellowshipRole, NotificationCategory, PublicationKind, PublicationStatus
from portal.domain.fellowship.entities import FellowshipGroup, FellowshipMember, FellowshipNotificationPreference, Publication
from portal.domain.fellowship.notifications import (
    NOTIFICATION_TYPES,
    FellowshipNotificationEvent,
    NotificationAudience,
    NotificationDestination,
    NotificationType,
    eligible_categories,
    notification_data,
    notification_recipients,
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


# --- Recipients (ROO-150) --------------------------------------------------------------------


def _group(*, archived: bool = False) -> FellowshipGroup:
    return FellowshipGroup(
        id=uuid4(),
        fellowship_id=FELLOWSHIP_ID,
        name="G",
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        archived_at=datetime(2026, 11, 2, tzinfo=UTC) if archived else None,
    )


def _publication(author: FellowshipMember, *, groups=(), status=PublicationStatus.ACTIVE) -> Publication:
    return Publication(
        id=uuid4(),
        fellowship_id=FELLOWSHIP_ID,
        kind=PublicationKind.ANNOUNCEMENT,
        author_user_id=author.user_id,
        author_membership_id=author.membership_id,
        body="Hello",
        audience_scope=AudienceScope.GROUPS if groups else AudienceScope.FELLOWSHIP,
        audience_group_ids=[group.id for group in groups],
        status=status,
        created_at=datetime(2026, 11, 3, tzinfo=UTC),
    )


def _event(notification_type: NotificationType, **ids) -> FellowshipNotificationEvent:
    return FellowshipNotificationEvent(type=notification_type, fellowship_id=FELLOWSHIP_ID, **ids)


def _users(members) -> set:
    return {item.user_id for item in members}


def test_management_events_reach_owners_and_admins_but_never_the_actor() -> None:
    owner, admin, leader = member(FellowshipRole.OWNER), member(FellowshipRole.ADMIN), member(FellowshipRole.GROUP_LEADER, group_id=uuid4())
    members = [owner, admin, leader, member(FellowshipRole.MEMBER)]

    recipients = notification_recipients(_event(NotificationType.APPLICATION_SUBMITTED), members, groups=[])
    assert _users(recipients) == {owner.user_id, admin.user_id}

    recipients = notification_recipients(_event(NotificationType.APPLICATION_SUBMITTED, actor_user_id=admin.user_id), members, groups=[])
    assert _users(recipients) == {owner.user_id}


def test_group_and_role_changes_reach_only_the_affected_current_member() -> None:
    owner, target = member(FellowshipRole.OWNER), member(FellowshipRole.MEMBER)
    event = _event(NotificationType.MEMBER_ROLE_CHANGED, actor_user_id=owner.user_id, subject_user_id=target.user_id)

    assert _users(notification_recipients(event, [owner, target], groups=[])) == {target.user_id}
    assert notification_recipients(event, [owner], groups=[]) == []


def test_content_audience_follows_the_publication_audience_and_skips_the_author() -> None:
    group, other = _group(), _group()
    owner, admin_in_group = member(FellowshipRole.OWNER), member(FellowshipRole.ADMIN, group_id=group.id)
    leader, in_group = member(FellowshipRole.GROUP_LEADER, group_id=group.id), member(FellowshipRole.MEMBER, group_id=group.id)
    outsider = member(FellowshipRole.MEMBER, group_id=other.id)
    members = [owner, admin_in_group, leader, in_group, outsider]

    group_only = _publication(leader, groups=[group])
    event = _event(NotificationType.ANNOUNCEMENT_PUBLISHED, actor_user_id=leader.user_id, publication_id=group_only.id)
    # The Owner reads every Group's content but is not this Group's audience.
    assert _users(notification_recipients(event, members, groups=[group, other], publication=group_only)) == {admin_in_group.user_id, in_group.user_id}

    everyone = _publication(leader)
    event = _event(NotificationType.ANNOUNCEMENT_PUBLISHED, actor_user_id=leader.user_id, publication_id=everyone.id)
    assert _users(notification_recipients(event, members, groups=[group, other], publication=everyone)) == {
        owner.user_id,
        admin_in_group.user_id,
        in_group.user_id,
        outsider.user_id,
    }


@pytest.mark.parametrize("status", [PublicationStatus.HIDDEN, PublicationStatus.WITHDRAWN])
def test_hidden_or_withdrawn_content_notifies_nobody(status) -> None:
    owner, author = member(FellowshipRole.OWNER), member(FellowshipRole.MEMBER)
    publication = _publication(author, status=status)

    for notification_type in (NotificationType.ANNOUNCEMENT_PUBLISHED, NotificationType.COMMENT_CREATED):
        event = _event(notification_type, publication_id=publication.id)
        assert notification_recipients(event, [owner, author], groups=[], publication=publication) == []
    assert notification_recipients(_event(NotificationType.ANNOUNCEMENT_PUBLISHED, publication_id=uuid4()), [owner], groups=[]) == []


def test_responses_reach_the_author_under_the_membership_they_wrote_with() -> None:
    author, commenter = member(FellowshipRole.MEMBER), member(FellowshipRole.MEMBER)
    publication = _publication(author)
    rejoined = author.model_copy(update={"membership_id": uuid4()})

    event = _event(NotificationType.COMMENT_CREATED, actor_user_id=commenter.user_id, publication_id=publication.id)
    assert _users(notification_recipients(event, [author, commenter], groups=[], publication=publication)) == {author.user_id}
    assert notification_recipients(event, [rejoined, commenter], groups=[], publication=publication) == []

    own = _event(NotificationType.COMMENT_CREATED, actor_user_id=author.user_id, publication_id=publication.id)
    assert notification_recipients(own, [author], groups=[], publication=publication) == []


def test_care_requests_reach_the_group_leaders_then_fall_back_to_owners_and_admins() -> None:
    group = _group()
    owner, admin = member(FellowshipRole.OWNER), member(FellowshipRole.ADMIN)
    leader, requester = member(FellowshipRole.GROUP_LEADER, group_id=group.id), member(FellowshipRole.MEMBER, group_id=group.id)
    unassigned = member(FellowshipRole.MEMBER)
    members = [owner, admin, leader, requester, unassigned]

    def care(subject):
        return _event(NotificationType.CARE_REQUESTED, actor_user_id=subject.user_id, subject_user_id=subject.user_id)

    assert _users(notification_recipients(care(requester), members, groups=[group])) == {leader.user_id}
    assert _users(notification_recipients(care(unassigned), members, groups=[group])) == {owner.user_id, admin.user_id}
    # A Group Leader never manages their own care: their request goes to the other managers.
    assert _users(notification_recipients(care(leader), members, groups=[group])) == {owner.user_id, admin.user_id}
    # A requester who has since left reaches nobody.
    assert notification_recipients(care(requester), [owner, admin, leader], groups=[group]) == []


def test_awaiting_leader_reaches_managers_only_while_the_group_still_has_no_leader() -> None:
    group, archived = _group(), _group(archived=True)
    owner, admin = member(FellowshipRole.OWNER), member(FellowshipRole.ADMIN)

    event = _event(NotificationType.GROUP_AWAITING_LEADER, group_id=group.id)
    assert _users(notification_recipients(event, [owner, admin], groups=[group])) == {owner.user_id, admin.user_id}

    appointed = member(FellowshipRole.GROUP_LEADER, group_id=group.id)
    assert notification_recipients(event, [owner, admin, appointed], groups=[group]) == []
    assert notification_recipients(_event(NotificationType.GROUP_AWAITING_LEADER, group_id=archived.id), [owner], groups=[archived]) == []


def test_an_approval_opens_the_fellowship_and_a_rejection_opens_the_applicants_own_attempt() -> None:
    application_id = uuid4()

    assert _event(NotificationType.APPLICATION_DECIDED, approved=True).push_data() == {
        "type": "application.decided",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "fellowship",
    }
    assert _event(NotificationType.APPLICATION_DECIDED, approved=False, application_id=application_id).push_data() == {
        "type": "application.decided",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "my_applications",
        "applicationId": str(application_id),
    }
    with pytest.raises(ValueError):
        _event(NotificationType.APPLICATION_DECIDED, approved=False).push_data()
    with pytest.raises(ValueError):
        _event(NotificationType.APPLICATION_SUBMITTED, application_id=application_id).push_data()


def test_the_event_builds_the_push_data_for_its_destination() -> None:
    publication_id = uuid4()
    event = _event(NotificationType.GATHERING_CANCELLED, actor_user_id=uuid4(), publication_id=publication_id, occurrence_date=date(2026, 12, 6))

    assert event.push_data() == {
        "type": "gathering.cancelled",
        "fellowshipId": str(FELLOWSHIP_ID),
        "destination": "gathering",
        "publicationId": str(publication_id),
        "occurrenceDate": "2026-12-06",
    }
    care = _event(NotificationType.CARE_REQUESTED, actor_user_id=uuid4(), subject_user_id=uuid4())
    assert care.push_data() == {"type": "care.requested", "fellowshipId": str(FELLOWSHIP_ID), "destination": "care_records"}
