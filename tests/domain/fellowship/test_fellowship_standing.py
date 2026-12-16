"""A person's current standing with one Fellowship, derived from stored facts (ROO-326)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from portal.domain.fellowship.constants import ApplicationStatus, FellowshipStanding
from portal.domain.fellowship.entities import FellowshipRelation

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
USER_ID = uuid4()
APPLICATION_ID = uuid4()
MEMBER = {"membership_began_at": START + timedelta(days=1), "membership_is_active": True}
ENDED = {"membership_began_at": START + timedelta(days=1), "membership_is_active": False}
EARLIER_ENDED = {"membership_began_at": START - timedelta(days=1), "membership_is_active": False}


def relation(status: ApplicationStatus | None = None, **facts) -> FellowshipRelation:
    application = {} if status is None else {"application_id": APPLICATION_ID, "application_status": status, "application_created_at": START}
    return FellowshipRelation(user_id=USER_ID, **{"fellowship_is_dissolved": False, **application, **facts})


@pytest.mark.parametrize(
    "facts, standing",
    [
        (relation(), FellowshipStanding.UNAVAILABLE),
        (relation(ApplicationStatus.PENDING), FellowshipStanding.PENDING),
        (relation(ApplicationStatus.REJECTED), FellowshipStanding.REJECTED),
        (relation(ApplicationStatus.REJECTED, application_dismissed_at=START), FellowshipStanding.DISMISSED),
        (relation(ApplicationStatus.CANCELLED, application_decided_by_user_id=USER_ID), FellowshipStanding.WITHDRAWN),
        (relation(ApplicationStatus.CANCELLED), FellowshipStanding.UNAVAILABLE),
        (relation(**MEMBER), FellowshipStanding.MEMBER),
        (relation(**ENDED), FellowshipStanding.MEMBERSHIP_ENDED),
        (relation(ApplicationStatus.REJECTED, **MEMBER), FellowshipStanding.MEMBER),
        (relation(ApplicationStatus.REJECTED, **ENDED), FellowshipStanding.MEMBERSHIP_ENDED),
        (relation(ApplicationStatus.APPROVED, **ENDED), FellowshipStanding.MEMBERSHIP_ENDED),
        (relation(ApplicationStatus.PENDING, **EARLIER_ENDED), FellowshipStanding.PENDING),
        (relation(ApplicationStatus.REJECTED, **EARLIER_ENDED), FellowshipStanding.REJECTED),
    ],
)
def test_the_latest_event_decides_the_standing(facts: FellowshipRelation, standing: FellowshipStanding) -> None:
    assert facts.standing == standing


@pytest.mark.parametrize("facts", [{"application_decided_by_user_id": uuid4()}, {**ENDED}], ids=["application", "membership"])
def test_only_a_person_with_a_relation_learns_that_the_fellowship_was_dissolved(facts: dict) -> None:
    assert relation(ApplicationStatus.CANCELLED, fellowship_is_dissolved=True, **facts).standing == FellowshipStanding.DISSOLVED
    assert relation(fellowship_is_dissolved=True).standing == FellowshipStanding.UNAVAILABLE


def test_only_a_current_application_names_its_attempt() -> None:
    assert relation(ApplicationStatus.PENDING).current_application_id == APPLICATION_ID
    assert relation(ApplicationStatus.REJECTED).current_application_id == APPLICATION_ID
    assert relation(ApplicationStatus.REJECTED, application_dismissed_at=START).current_application_id is None
    assert relation(ApplicationStatus.REJECTED, **MEMBER).current_application_id is None
