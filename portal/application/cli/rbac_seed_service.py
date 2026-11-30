"""
RBAC seed use case for CLI.
"""

import time
from dataclasses import dataclass, fields
from typing import Any, Callable, Optional

import click

from portal.cli.datas.rbac_seed_data import SUPPORTED_LOCALES, parent_resources, resources, seed_verbs
from portal.libs.consts.enums import ResourceType
from portal.libs.database import Session
from portal.libs.logger import logger
from portal.models import (
    AuthPermission,
    AuthPermissionTranslation,
    AuthResource,
    AuthResourceTranslation,
    AuthRole,
    AuthRolePermission,
    AuthRoleTranslation,
    AuthUserRole,
    AuthVerb,
    AuthVerbTranslation,
    SystemLocale,
)

ADMIN_ROLE_CODE = "admin"
ADMIN_ROLE_NAMES = {"zh-TW": "系統管理員", "zh-CN": "系统管理员", "en": "Administrator"}
# Permissions the `admin` role is never granted by the seed.
ADMIN_EXCLUDED_PERMISSION_PREFIXES = ("system:resource:", "system:verb:", "system:fcm_device:", "comms:notification")


def _normalize_locale_code(locale_code: str) -> str:
    return locale_code.strip().replace("_", "-").lower()


def _build_locale_variants(locale_row: dict[str, Any]) -> set[str]:
    language_code = (locale_row.get("language_code") or "").strip()
    script_code = (locale_row.get("script_code") or "").strip()
    region_code = (locale_row.get("region_code") or "").strip()
    variants: set[str] = set()
    if language_code:
        variants.add(_normalize_locale_code(language_code))
    if language_code and region_code:
        variants.add(_normalize_locale_code(f"{language_code}-{region_code}"))
    if language_code and script_code and region_code:
        variants.add(_normalize_locale_code(f"{language_code}-{script_code}-{region_code}"))
    return variants


def _resolve_locale_id(locale_rows: list[dict[str, Any]], target_locale: str) -> Optional[str]:
    normalized_target = _normalize_locale_code(target_locale)
    for locale_row in locale_rows:
        if normalized_target in _build_locale_variants(locale_row):
            return str(locale_row["id"])
    return None


def _locale_text(entry: dict[str, Any], locale_code: str, fallback_field: str, translation_key: str = "translations") -> str:
    translations = entry.get(translation_key) or {}
    fallback_value = entry.get(fallback_field) or ""
    return translations.get(locale_code) or translations.get("en") or fallback_value


def _resource_sequence_builder() -> Callable[[Any], float]:
    """Menu order for resources written in one run: seed order offset from the run's start time."""
    sequence_base = time.time()
    sequence_counter = 0

    def build(raw_sequence: Any) -> float:
        nonlocal sequence_counter
        sequence_counter += 1
        if isinstance(raw_sequence, int):
            return sequence_base + (raw_sequence / 1000) + (sequence_counter / 1_000_000)
        if isinstance(raw_sequence, float):
            return raw_sequence
        return sequence_base + (sequence_counter / 1_000_000)

    return build


def _permission_text(permission_code: str, seed_resource: dict[str, Any], seed_verb: dict[str, Any], locale_code: str) -> tuple[str, str]:
    """Localized (name, description) of a resource × verb permission."""
    resource_name = _locale_text(entry=seed_resource, locale_code=locale_code, fallback_field="name")
    verb_name = _locale_text(entry=seed_verb, locale_code=locale_code, fallback_field="display_name")
    name = f"{resource_name} {verb_name}".strip()
    resource_description = _locale_text(entry=seed_resource, locale_code=locale_code, fallback_field="description", translation_key="description_translations")
    description = f"{resource_description} ({verb_name})".strip() if resource_description else f"Permission for {permission_code}"
    return name, description


async def _load_locale_id_map(session: Session) -> dict[str, str]:
    """Locale id for each of SUPPORTED_LOCALES; raises when any is missing."""
    locale_rows = await (
        session.select(SystemLocale.id, SystemLocale.language_code, SystemLocale.script_code, SystemLocale.region_code)
        .where(SystemLocale.is_deleted == False)
        .where(SystemLocale.is_active == True)
        .fetch()
    )
    locale_id_map = {locale_code: _resolve_locale_id(locale_rows=locale_rows, target_locale=locale_code) for locale_code in SUPPORTED_LOCALES}
    missing_locales = [locale_code for locale_code, locale_id in locale_id_map.items() if not locale_id]
    if missing_locales:
        raise ValueError(f"Missing locales required by RBAC seed: {', '.join(missing_locales)}. Run `init-locales` first.")
    return locale_id_map


async def clear_rbac_data(session: Session) -> None:
    """
    Delete all RBAC rows (associations, translations, catalog, roles).
    Does not commit; caller owns the transaction boundary.
    """
    await session.delete(AuthUserRole).execute()
    await session.delete(AuthRolePermission).execute()
    await session.delete(AuthRoleTranslation).execute()
    await session.delete(AuthPermissionTranslation).execute()
    await session.delete(AuthPermission).execute()
    await session.delete(AuthResourceTranslation).execute()
    await session.delete(AuthVerbTranslation).execute()
    # Child resources before parents (self-referential pid).
    await session.delete(AuthResource).where(AuthResource.pid.isnot(None)).execute()
    await session.delete(AuthResource).execute()
    await session.delete(AuthVerb).execute()
    await session.delete(AuthRole).execute()


async def run_rbac_reset(session: Session) -> None:
    """
    Wipe all RBAC data and re-seed from rbac_seed_data.
    """
    click.echo(click.style("Clearing all RBAC data...", fg="yellow"))
    try:
        await clear_rbac_data(session)
    except Exception as e:
        await session.rollback()
        click.echo(click.style(f"RBAC reset failed while clearing: {e}", fg="red"))
        logger.exception(e)
        raise

    click.echo(click.style("Re-seeding RBAC from seed data...", fg="cyan"))
    await run_rbac_seed(session)
    logger.info("RBAC reset completed.")


async def run_rbac_seed(session: Session):
    """
    Seed verbs, resources, permissions, roles, and role-permission mappings.
    Idempotent: uses ON CONFLICT DO NOTHING on unique keys.
    :param session:
    :return:
    """

    build_resource_sequence = _resource_sequence_builder()

    try:
        # Load seed data from portal.cli.datas.rbac_seed_data

        # 1) Seed verbs
        verbs = seed_verbs
        for v in verbs:
            await (
                session.insert(AuthVerb)
                .values(action=v["action"], is_active=True)
                .on_conflict_do_update(index_elements=["action"], set_=dict(is_active=True))
                .execute()
            )

        # 2) Seed parent resources for grouping
        # parent_resources imported
        for pr in parent_resources:
            parent_sequence = build_resource_sequence(pr.get("sequence"))
            parent_is_visible = bool(pr.get("is_visible", True))
            await (
                session.insert(AuthResource)
                .values(
                    id=pr.get("id"),
                    code=pr["code"],
                    key=pr.get("key", pr["code"]).upper(),
                    icon=pr.get("icon"),
                    path=pr.get("path"),
                    sequence=parent_sequence,
                    type=pr.get("type", ResourceType.GENERAL.value),
                    is_visible=parent_is_visible,
                )
                .on_conflict_do_update(
                    index_elements=["code"],
                    set_=dict(
                        key=pr.get("key", pr["code"]).upper(),
                        icon=pr.get("icon"),
                        path=pr.get("path"),
                        pid=pr.get("pid"),
                        sequence=parent_sequence,
                        type=pr.get("type", ResourceType.GENERAL.value),
                        is_visible=parent_is_visible,
                    ),
                )
                .execute()
            )

        # resources imported
        for r in resources:
            resource_type_value = r.get("type", ResourceType.GENERAL.value)
            resource_sequence = build_resource_sequence(r.get("sequence"))
            resource_is_visible = bool(r.get("is_visible", True))
            await (
                session.insert(AuthResource)
                .values(
                    code=r["code"],
                    key=r.get("key", r["code"]),
                    icon=r.get("icon"),
                    path=r.get("path"),
                    pid=r.get("pid"),
                    sequence=resource_sequence,
                    type=resource_type_value,
                    is_visible=resource_is_visible,
                )
                .on_conflict_do_update(
                    index_elements=["code"],
                    set_=dict(
                        key=r.get("key", r["code"]),
                        icon=r.get("icon"),
                        path=r.get("path"),
                        pid=r.get("pid"),
                        sequence=resource_sequence,
                        type=resource_type_value,
                        is_visible=resource_is_visible,
                    ),
                )
                .execute()
            )

        # 4) Fetch current verbs/resources for id mapping
        locale_id_map = await _load_locale_id_map(session)

        verb_rows = await session.select(AuthVerb).fetch()
        resource_rows = await session.select(AuthResource).fetch()
        action_to_verb_id = {row["action"]: row["id"] for row in verb_rows}
        resource_code_to = {row["code"]: row for row in resource_rows}

        # 4.1) Seed verb translations
        for v in verbs:
            verb_id = action_to_verb_id.get(v["action"])
            if not verb_id:
                continue
            for locale_code in SUPPORTED_LOCALES:
                locale_id = locale_id_map.get(locale_code)
                if not locale_id:
                    continue
                localized_name = _locale_text(entry=v, locale_code=locale_code, fallback_field="display_name")
                await (
                    session.insert(AuthVerbTranslation)
                    .values(verb_id=verb_id, locale_id=locale_id, name=localized_name)
                    .on_conflict_do_update(index_elements=["verb_id", "locale_id"], set_=dict(name=localized_name))
                    .execute()
                )

        # 4.2) Seed resource translations
        all_resources = parent_resources + resources
        seed_resource_map = {item["code"]: item for item in all_resources}
        for resource_code, resource_row in resource_code_to.items():
            seed_item = seed_resource_map.get(resource_code)
            if not seed_item:
                continue
            for locale_code in SUPPORTED_LOCALES:
                locale_id = locale_id_map.get(locale_code)
                if not locale_id:
                    continue
                localized_name = _locale_text(entry=seed_item, locale_code=locale_code, fallback_field="name")
                localized_description = _locale_text(
                    entry=seed_item, locale_code=locale_code, fallback_field="description", translation_key="description_translations"
                )
                await (
                    session.insert(AuthResourceTranslation)
                    .values(resource_id=resource_row["id"], locale_id=locale_id, name=localized_name, description=localized_description)
                    .on_conflict_do_update(index_elements=["resource_id", "locale_id"], set_=dict(name=localized_name, description=localized_description))
                    .execute()
                )

        # 5) Seed permissions: resource x verb (skip parent-only resources)
        for res_code, res in resource_code_to.items():
            if ":" not in res_code:
                continue
            for action, verb_id in action_to_verb_id.items():
                code = f"{res_code}:{action}"
                await (
                    session.insert(AuthPermission)
                    .values(code=code, resource_id=res["id"], verb_id=verb_id, is_active=True)
                    .on_conflict_do_update(index_elements=["code"], set_=dict(is_active=True))
                    .execute()
                )

        # 6) Roles: keep only one role `admin`
        # Delete all roles (cascades will clean associations)
        await session.delete(AuthRole).execute()
        # Insert fresh `admin` role
        await session.insert(AuthRole).values(code=ADMIN_ROLE_CODE, is_active=True).execute()

        # Permissions lookup
        perm_rows = await session.select(AuthPermission).fetch()
        code_to_perm = {row["code"]: row for row in perm_rows}

        # 6.1) Seed permission translations
        action_seed_map = {item["action"]: item for item in verbs}
        for permission_code, permission_row in code_to_perm.items():
            split_code = permission_code.rsplit(":", 1)
            if len(split_code) != 2:
                continue
            resource_code, action = split_code
            seed_resource = seed_resource_map.get(resource_code, {})
            seed_verb = action_seed_map.get(action, {})
            for locale_code in SUPPORTED_LOCALES:
                locale_id = locale_id_map.get(locale_code)
                if not locale_id:
                    continue
                localized_permission_name, localized_permission_description = _permission_text(
                    permission_code=permission_code, seed_resource=seed_resource, seed_verb=seed_verb, locale_code=locale_code
                )
                await (
                    session.insert(AuthPermissionTranslation)
                    .values(
                        permission_id=permission_row["id"], locale_id=locale_id, name=localized_permission_name, description=localized_permission_description
                    )
                    .on_conflict_do_update(
                        index_elements=["permission_id", "locale_id"], set_=dict(name=localized_permission_name, description=localized_permission_description)
                    )
                    .execute()
                )

        # 7) Grant permissions to `admin`: all except resource:* and verb:*
        # Fetch admin role id
        admin_row = await session.select(AuthRole).where(AuthRole.code == ADMIN_ROLE_CODE).fetchrow()
        if admin_row:
            for locale_code in SUPPORTED_LOCALES:
                locale_id = locale_id_map.get(locale_code)
                if not locale_id:
                    continue
                role_name = ADMIN_ROLE_NAMES.get(locale_code) or ADMIN_ROLE_NAMES["en"]
                await (
                    session.insert(AuthRoleTranslation)
                    .values(role_id=admin_row["id"], locale_id=locale_id, name=role_name)
                    .on_conflict_do_update(index_elements=["role_id", "locale_id"], set_=dict(name=role_name))
                    .execute()
                )

        inserted_count = 0
        if admin_row:
            for p_code, perm_row in code_to_perm.items():
                if p_code.startswith(ADMIN_EXCLUDED_PERMISSION_PREFIXES):
                    continue
                await (
                    session.insert(AuthRolePermission)
                    .values(role_id=admin_row["id"], permission_id=perm_row["id"])
                    .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
                    .execute()
                )
                inserted_count += 1

        await session.commit()
        click.echo(click.style("RBAC initialized successfully.", fg="bright_green"))
        logger.info(f"RBAC init completed. role-permissions inserted/ensured: {inserted_count}")
    except Exception as e:
        await session.rollback()
        click.echo(click.style(f"RBAC init failed: {e}", fg="red"))
        logger.exception(e)
        raise


@dataclass
class RbacSyncResult:
    """Rows inserted by one sync run, by kind."""

    verbs: int = 0
    verb_translations: int = 0
    resources: int = 0
    resource_translations: int = 0
    permissions: int = 0
    permission_translations: int = 0
    roles: int = 0
    role_translations: int = 0
    admin_grants: int = 0

    @property
    def total(self) -> int:
        return sum(getattr(self, field.name) for field in fields(self))


def _inserted_count(status: str) -> int:
    """Row count from an asyncpg command status such as 'INSERT 0 1'."""
    return int(status.rsplit(" ", 1)[-1])


async def sync_rbac_catalog(session: Session) -> RbacSyncResult:
    """
    Insert the seed RBAC catalog rows that are missing and grant `admin` every seed permission it lacks.

    Insert-only: never deletes or updates a row, so existing resources keep their fields and menu order,
    other roles keep their permissions, and user-role assignments are untouched.
    Does not commit; caller owns the transaction boundary.
    """
    result = RbacSyncResult()
    build_resource_sequence = _resource_sequence_builder()
    locale_id_map = await _load_locale_id_map(session)

    # 1) Verbs
    for verb in seed_verbs:
        status = await session.insert(AuthVerb).values(action=verb["action"], is_active=True).on_conflict_do_nothing(index_elements=["action"]).execute()
        result.verbs += _inserted_count(status)

    # 2) Parent resources, then leaf resources (sequence is only computed for new rows)
    for parent in parent_resources:
        status = await (
            session.insert(AuthResource)
            .values(
                id=parent.get("id"),
                code=parent["code"],
                key=parent.get("key", parent["code"]).upper(),
                icon=parent.get("icon"),
                path=parent.get("path"),
                sequence=build_resource_sequence(parent.get("sequence")),
                type=parent.get("type", ResourceType.GENERAL.value),
                is_visible=bool(parent.get("is_visible", True)),
            )
            .on_conflict_do_nothing(index_elements=["code"])
            .execute()
        )
        result.resources += _inserted_count(status)
    for resource in resources:
        status = await (
            session.insert(AuthResource)
            .values(
                code=resource["code"],
                key=resource.get("key", resource["code"]),
                icon=resource.get("icon"),
                path=resource.get("path"),
                pid=resource.get("pid"),
                sequence=build_resource_sequence(resource.get("sequence")),
                type=resource.get("type", ResourceType.GENERAL.value),
                is_visible=bool(resource.get("is_visible", True)),
            )
            .on_conflict_do_nothing(index_elements=["code"])
            .execute()
        )
        result.resources += _inserted_count(status)

    seed_resource_map = {item["code"]: item for item in parent_resources + resources}
    seed_verb_map = {item["action"]: item for item in seed_verbs}
    verb_id_by_action = {row["action"]: row["id"] for row in await session.select(AuthVerb).where(AuthVerb.action.in_(list(seed_verb_map))).fetch()}
    resource_id_by_code = {row["code"]: row["id"] for row in await session.select(AuthResource).where(AuthResource.code.in_(list(seed_resource_map))).fetch()}

    # 3) Verb and resource translations
    for action, verb_id in verb_id_by_action.items():
        for locale_code, locale_id in locale_id_map.items():
            name = _locale_text(entry=seed_verb_map[action], locale_code=locale_code, fallback_field="display_name")
            status = await (
                session.insert(AuthVerbTranslation)
                .values(verb_id=verb_id, locale_id=locale_id, name=name)
                .on_conflict_do_nothing(index_elements=["verb_id", "locale_id"])
                .execute()
            )
            result.verb_translations += _inserted_count(status)
    for code, resource_id in resource_id_by_code.items():
        seed_item = seed_resource_map[code]
        for locale_code, locale_id in locale_id_map.items():
            name = _locale_text(entry=seed_item, locale_code=locale_code, fallback_field="name")
            description = _locale_text(entry=seed_item, locale_code=locale_code, fallback_field="description", translation_key="description_translations")
            status = await (
                session.insert(AuthResourceTranslation)
                .values(resource_id=resource_id, locale_id=locale_id, name=name, description=description)
                .on_conflict_do_nothing(index_elements=["resource_id", "locale_id"])
                .execute()
            )
            result.resource_translations += _inserted_count(status)

    # 4) Permissions: seed leaf resource x seed verb, with translations
    seed_permission_codes: list[str] = []
    for code, resource_id in resource_id_by_code.items():
        if ":" not in code:
            continue
        for action, verb_id in verb_id_by_action.items():
            permission_code = f"{code}:{action}"
            seed_permission_codes.append(permission_code)
            status = await (
                session.insert(AuthPermission)
                .values(code=permission_code, resource_id=resource_id, verb_id=verb_id, is_active=True)
                .on_conflict_do_nothing(index_elements=["code"])
                .execute()
            )
            result.permissions += _inserted_count(status)

    permission_id_by_code = {
        row["code"]: row["id"] for row in await session.select(AuthPermission).where(AuthPermission.code.in_(seed_permission_codes)).fetch()
    }
    for permission_code, permission_id in permission_id_by_code.items():
        resource_code, action = permission_code.rsplit(":", 1)
        for locale_code, locale_id in locale_id_map.items():
            name, description = _permission_text(
                permission_code=permission_code, seed_resource=seed_resource_map[resource_code], seed_verb=seed_verb_map[action], locale_code=locale_code
            )
            status = await (
                session.insert(AuthPermissionTranslation)
                .values(permission_id=permission_id, locale_id=locale_id, name=name, description=description)
                .on_conflict_do_nothing(index_elements=["permission_id", "locale_id"])
                .execute()
            )
            result.permission_translations += _inserted_count(status)

    # 5) `admin` role: create only when missing, then grant the seed permissions it lacks
    status = await session.insert(AuthRole).values(code=ADMIN_ROLE_CODE, is_active=True).on_conflict_do_nothing(index_elements=["code"]).execute()
    result.roles += _inserted_count(status)
    admin_role_id = await session.select(AuthRole.id).where(AuthRole.code == ADMIN_ROLE_CODE).fetchval()
    for locale_code, locale_id in locale_id_map.items():
        status = await (
            session.insert(AuthRoleTranslation)
            .values(role_id=admin_role_id, locale_id=locale_id, name=ADMIN_ROLE_NAMES.get(locale_code) or ADMIN_ROLE_NAMES["en"])
            .on_conflict_do_nothing(index_elements=["role_id", "locale_id"])
            .execute()
        )
        result.role_translations += _inserted_count(status)
    for permission_code, permission_id in permission_id_by_code.items():
        if permission_code.startswith(ADMIN_EXCLUDED_PERMISSION_PREFIXES):
            continue
        status = await (
            session.insert(AuthRolePermission)
            .values(role_id=admin_role_id, permission_id=permission_id)
            .on_conflict_do_nothing(index_elements=["role_id", "permission_id"])
            .execute()
        )
        result.admin_grants += _inserted_count(status)

    return result


async def run_rbac_sync(session: Session) -> RbacSyncResult:
    """Run sync_rbac_catalog in one transaction and commit it."""
    try:
        result = await sync_rbac_catalog(session)
        await session.commit()
    except Exception as e:
        await session.rollback()
        click.echo(click.style(f"RBAC sync failed: {e}", fg="red"))
        logger.exception(e)
        raise
    logger.info(f"RBAC sync completed: {result}")
    return result
