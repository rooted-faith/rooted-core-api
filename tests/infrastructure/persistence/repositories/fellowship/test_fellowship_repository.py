"""FellowshipRepository aggregate summary reads against real PostgreSQL (rolled back after each test)."""

from uuid import UUID, uuid4

import pytest

from portal.domain.fellowship.constants import FellowshipRole
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session


async def _end_user(session: Session) -> UUID:
    auth_user_id = await session.fetchval(
        "INSERT INTO auth.\"user\" (email, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", f"{uuid4()}@example.test"
    )
    return await session.fetchval("INSERT INTO app.\"user\" (auth_user_id, created_by, updated_by) VALUES ($1, 'test', 'test') RETURNING id", auth_user_id)


@pytest.mark.asyncio
async def test_membership_summary_counts_active_members_operating_groups_and_own_group(db_session) -> None:
    if await db_session.fetchval("SELECT to_regclass('fellowship.\"group\"') IS NULL"):
        pytest.skip("fellowship.group table is not migrated yet")
    from tests.infrastructure.persistence.db import skip_unless_fellowship_description

    await skip_unless_fellowship_description(db_session)

    owner_id = await _end_user(db_session)
    admin_id = await _end_user(db_session)
    leader_id = await _end_user(db_session)
    member_id = await _end_user(db_session)
    unassigned_id = await _end_user(db_session)
    departed_id = await _end_user(db_session)

    fellowship_id = await db_session.fetchval(
        "INSERT INTO fellowship.fellowship (name, description, created_by, updated_by) VALUES ('Northside', 'Sundays', 'test', 'test') RETURNING id"
    )
    second_id = await db_session.fetchval("INSERT INTO fellowship.fellowship (name, created_by, updated_by) VALUES ('Riverside', 'test', 'test') RETURNING id")
    young_adults_id = await db_session.fetchval(
        'INSERT INTO fellowship."group" (fellowship_id, name, created_by, updated_by) VALUES ($1, \'Young adults\', \'test\', \'test\') RETURNING id',
        fellowship_id,
    )
    couples_id = await db_session.fetchval(
        'INSERT INTO fellowship."group" (fellowship_id, name, created_by, updated_by) VALUES ($1, \'Couples\', \'test\', \'test\') RETURNING id', fellowship_id
    )
    # Archived Group must not count toward operating_group_count.
    await db_session.execute(
        'INSERT INTO fellowship."group" (fellowship_id, name, archived_at, created_by, updated_by) VALUES ($1, \'Students 2025\', now(), \'test\', \'test\')',
        fellowship_id,
    )

    for user_id, role, group_id, is_deleted in (
        (owner_id, "owner", None, False),
        (admin_id, "admin", couples_id, False),
        (leader_id, "group_leader", young_adults_id, False),
        (member_id, "member", young_adults_id, False),
        (unassigned_id, "member", None, False),
        (departed_id, "member", young_adults_id, True),
    ):
        await db_session.execute(
            "INSERT INTO fellowship.membership (fellowship_id, user_id, role, group_id, is_deleted, covenant_accepted_at, created_by, updated_by) "
            "VALUES ($1, $2, $3, $4, $5, now(), 'test', 'test')",
            fellowship_id,
            user_id,
            role,
            group_id,
            is_deleted,
        )
    # Member also belongs to Riverside (no Groups).
    await db_session.execute(
        "INSERT INTO fellowship.membership (fellowship_id, user_id, role, covenant_accepted_at, created_by, updated_by) "
        "VALUES ($1, $2, 'member', now(), 'test', 'test')",
        second_id,
        member_id,
    )

    repo = FellowshipRepository(db_session)

    # get_membership now preserves group_id.
    member_row = await repo.get_membership(fellowship_id=fellowship_id, user_id=member_id)
    assert member_row is not None
    assert member_row.group_id == young_adults_id

    # Owner without Group: 5 active members (departed excluded), 2 operating Groups (archived excluded), my_group None.
    owner_summary = await repo.get_membership_summary(fellowship_id=fellowship_id, user_id=owner_id)
    assert owner_summary is not None
    assert owner_summary.active_member_count == 5
    assert owner_summary.operating_group_count == 2
    assert owner_summary.my_group is None

    # Admin in Couples: counts normally and leads the Group.
    admin_summary = await repo.get_membership_summary(fellowship_id=fellowship_id, user_id=admin_id)
    assert admin_summary is not None
    assert admin_summary.my_group is not None
    assert admin_summary.my_group.id == couples_id
    assert admin_summary.my_group.name == "Couples"
    assert admin_summary.my_group.member_count == 1
    assert admin_summary.my_group.is_group_leader is True

    # Group Leader in Young adults: departed member excluded from group member_count.
    leader_summary = await repo.get_membership_summary(fellowship_id=fellowship_id, user_id=leader_id)
    assert leader_summary is not None
    assert leader_summary.role == FellowshipRole.GROUP_LEADER
    assert leader_summary.my_group is not None
    assert leader_summary.my_group.member_count == 2
    assert leader_summary.my_group.is_group_leader is True

    # Member in two Fellowships via list_for_user: ordered by name, each with its own counts and my_group.
    listed = await repo.list_for_user(member_id)
    assert [item.name for item in listed] == ["Northside", "Riverside"]
    assert listed[0].active_member_count == 5
    assert listed[0].operating_group_count == 2
    assert listed[0].my_group is not None
    assert listed[0].my_group.id == young_adults_id
    assert listed[0].my_group.member_count == 2
    assert listed[0].my_group.is_group_leader is False
    assert listed[1].active_member_count == 1
    assert listed[1].operating_group_count == 0
    assert listed[1].my_group is None

    # Departed member gets None.
    assert await repo.get_membership_summary(fellowship_id=fellowship_id, user_id=departed_id) is None
