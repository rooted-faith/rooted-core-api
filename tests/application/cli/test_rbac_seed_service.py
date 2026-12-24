"""RBAC seed service. sync-rbac on real PostgreSQL: insert-only catalog sync that grants `admin` and leaves every other role alone."""

import pytest

from portal.application.cli.rbac_seed_service import sync_rbac_catalog
from portal.cli.datas.rbac_seed_data import SUPPORTED_LOCALES, seed_verbs
from portal.libs.consts.permission import Permission
from portal.libs.database import Session
from tests.fixtures.rolled_back_db import rolled_back_db_session  # noqa: F401 - pytest fixture

NEW_RESOURCE = "support:fellowship_report"
EXISTING_RESOURCE = "support:feedback"
CUSTOM_ROLE = "roo187_custom"


async def _sync_or_skip(session: Session):
    try:
        return await sync_rbac_catalog(session)
    except ValueError as error:
        if "Missing locales" in str(error):
            pytest.skip(f"Database has no seeded locales: {error}")
        raise


async def _role_permission_codes(session: Session, role_code: str) -> set[str]:
    rows = await session.fetch(
        """
        SELECT p.code FROM auth.role_permission rp
        JOIN auth.role r ON r.id = rp.role_id
        JOIN auth.permission p ON p.id = rp.permission_id
        WHERE r.code = $1
        """,
        role_code,
    )
    return {row["code"] for row in rows}


async def _resource_snapshot(session: Session, code: str) -> dict:
    row = await session.fetchrow("SELECT id, key, icon, path, sequence, pid, type, is_visible FROM auth.resource WHERE code = $1", code)
    names = await session.fetch("SELECT locale_id, name, description FROM auth.resource_translation WHERE resource_id = $1 ORDER BY locale_id", row["id"])
    return {"row": row, "names": names}


@pytest.mark.asyncio
async def test_sync_rbac_catalog_adds_missing_rows_and_keeps_other_roles(rolled_back_db_session: Session) -> None:
    # Baseline: the catalog as the seed data describes it, whatever the database held before.
    await _sync_or_skip(rolled_back_db_session)

    # A database seeded before ROO-145: the Fellowship report resource (and its permissions) is missing.
    await rolled_back_db_session.fetchval("DELETE FROM auth.resource WHERE code = $1 RETURNING id", NEW_RESOURCE)

    # Operator edits to an existing resource must survive.
    await rolled_back_db_session.fetchval(
        "UPDATE auth.resource SET icon = 'CustomIcon', path = '/custom', sequence = 42.5 WHERE code = $1 RETURNING id", EXISTING_RESOURCE
    )
    await rolled_back_db_session.fetchval(
        """
        UPDATE auth.resource_translation SET name = 'Custom name'
        WHERE resource_id = (SELECT id FROM auth.resource WHERE code = $1) RETURNING id
        """,
        EXISTING_RESOURCE,
    )

    # `admin` lost one existing grant; sync should give it back.
    await rolled_back_db_session.fetchval(
        """
        DELETE FROM auth.role_permission
        WHERE role_id = (SELECT id FROM auth.role WHERE code = 'admin')
          AND permission_id = (SELECT id FROM auth.permission WHERE code = $1)
        RETURNING role_id
        """,
        f"{EXISTING_RESOURCE}:update",
    )

    # A custom role with one permission, and an Admin User holding both roles.
    custom_role_id = await rolled_back_db_session.fetchval(
        "INSERT INTO auth.role (code, is_active, created_by, updated_by) VALUES ($1, true, 'test', 'test') RETURNING id", CUSTOM_ROLE
    )
    await rolled_back_db_session.fetchval(
        "INSERT INTO auth.role_permission (role_id, permission_id) SELECT $1, id FROM auth.permission WHERE code = $2 RETURNING role_id",
        custom_role_id,
        f"{EXISTING_RESOURCE}:read",
    )
    user_id = await rolled_back_db_session.fetchval(
        "INSERT INTO auth.user (email, created_by, updated_by) VALUES ('roo187-sync@example.test', 'test', 'test') RETURNING id"
    )
    await rolled_back_db_session.fetchval(
        "INSERT INTO auth.user_role (user_id, role_id) SELECT $1, id FROM auth.role WHERE code IN ('admin', $2) RETURNING user_id", user_id, CUSTOM_ROLE
    )

    existing_before = await _resource_snapshot(rolled_back_db_session, EXISTING_RESOURCE)
    admin_role_id_before = await rolled_back_db_session.fetchval("SELECT id FROM auth.role WHERE code = 'admin'")

    result = await sync_rbac_catalog(rolled_back_db_session)

    new_permissions = {f"{NEW_RESOURCE}:{verb['action']}" for verb in seed_verbs}
    assert result.resources == 1
    assert result.resource_translations == len(SUPPORTED_LOCALES)
    assert result.permissions == len(new_permissions)
    assert result.permission_translations == len(new_permissions) * len(SUPPORTED_LOCALES)
    assert result.admin_grants == len(new_permissions) + 1
    assert result.verbs == 0
    assert result.roles == 0

    admin_codes = await _role_permission_codes(rolled_back_db_session, "admin")
    assert new_permissions <= admin_codes
    assert f"{EXISTING_RESOURCE}:update" in admin_codes
    assert await rolled_back_db_session.fetchval("SELECT id FROM auth.role WHERE code = 'admin'") == admin_role_id_before

    assert await _role_permission_codes(rolled_back_db_session, CUSTOM_ROLE) == {f"{EXISTING_RESOURCE}:read"}
    user_roles = await rolled_back_db_session.fetch("SELECT r.code FROM auth.user_role ur JOIN auth.role r ON r.id = ur.role_id WHERE ur.user_id = $1", user_id)
    assert {row["code"] for row in user_roles} == {"admin", CUSTOM_ROLE}

    assert await _resource_snapshot(rolled_back_db_session, EXISTING_RESOURCE) == existing_before

    repeat = await sync_rbac_catalog(rolled_back_db_session)
    assert repeat.total == 0


@pytest.mark.asyncio
async def test_sync_grants_all_feedback_verbs_to_admin(rolled_back_db_session: Session) -> None:
    await _sync_or_skip(rolled_back_db_session)
    codes = await _role_permission_codes(rolled_back_db_session, "admin")
    feedback = Permission.SUPPORT_FEEDBACK
    expected = {"support:feedback:read", "support:feedback:create", "support:feedback:update", "support:feedback:delete"}
    assert {feedback.read, feedback.create, feedback.modify, feedback.delete} == expected
    assert expected <= codes
