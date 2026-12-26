"""Real PostgreSQL sessions for persistence tests; skipped when no database is reachable."""

import asyncio

import pytest

from portal.libs.database import Session
from portal.libs.database.aio_pg import PostgresConnection


async def open_session_or_skip(use_pool: bool = False) -> Session:
    session = Session(echo=False, use_poll=use_pool, postgres_connection=PostgresConnection())
    try:
        await asyncio.wait_for(session.fetchval("SELECT 1"), timeout=3)
    except Exception as error:  # noqa: BLE001 - no reachable database means nothing to test
        await session.close()
        pytest.skip(f"PostgreSQL not reachable: {error}")
    return session


async def fellowship_description_column_present(session: Session) -> bool:
    """Whether fellowship.fellowship.description exists (ROO-191 human migration)."""
    return bool(
        await session.fetchval(
            "SELECT EXISTS ("
            " SELECT 1 FROM information_schema.columns"
            " WHERE table_schema = 'fellowship' AND table_name = 'fellowship' AND column_name = 'description'"
            ")"
        )
    )


async def skip_unless_fellowship_description(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-191 selects fellowship.description; skip until the human migration checklist is applied."""
    if await fellowship_description_column_present(session):
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-191 description column is not migrated yet (docs/migrations/roo-191-fellowship-description-checklist.md)")


async def invitation_name_column_present(session: Session) -> bool:
    """Whether fellowship.invitation.name exists (ROO-192 human migration)."""
    return bool(
        await session.fetchval(
            "SELECT EXISTS ( SELECT 1 FROM information_schema.columns WHERE table_schema = 'fellowship' AND table_name = 'invitation' AND column_name = 'name')"
        )
    )


async def skip_unless_invitation_name(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-192 selects invitation.name; skip until the human migration checklist is applied."""
    if await invitation_name_column_present(session):
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-192 invitation name column is not migrated yet (docs/migrations/roo-192-invitation-name-checklist.md)")


async def invitation_management_revision_present(session: Session) -> bool:
    """Whether ROO-221 usage_count and nullable name are migrated."""
    return bool(
        await session.fetchval(
            "SELECT EXISTS ("
            " SELECT 1 FROM information_schema.columns"
            " WHERE table_schema = 'fellowship' AND table_name = 'invitation' AND column_name = 'usage_count'"
            ") AND EXISTS ("
            " SELECT 1 FROM information_schema.columns"
            " WHERE table_schema = 'fellowship' AND table_name = 'invitation'"
            "   AND column_name = 'name' AND is_nullable = 'YES'"
            ")"
        )
    )


async def skip_unless_invitation_management_revision(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-221 invitation management revision schema; skip until the human migration checklist is applied."""
    if await invitation_management_revision_present(session):
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-221 invitation management revision is not migrated yet (docs/migrations/roo-221-invitation-management-revision-checklist.md)")


async def gathering_map_links_present(session: Session) -> bool:
    """Whether all three gathering destination holders have destination_map_url (ROO-236 human migration)."""
    count = await session.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'fellowship' AND column_name = 'destination_map_url'"
        " AND table_name IN ('publication_gathering', 'gathering_rule_version', 'gathering_occurrence_exception')"
    )
    return count == 3


async def skip_unless_gathering_map_links(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-236 reads and writes destination_map_url; skip until the human migration checklist is applied."""
    if await gathering_map_links_present(session):
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-236 map-link destination columns are not migrated yet (docs/migrations/roo-236-gathering-map-link-destinations-checklist.md)")


async def report_privacy_disclosure_check_present(session: Session) -> bool:
    """Whether fellowship.report ck_report_reason accepts privacy_disclosure (ROO-196 human migration)."""
    definition = await session.fetchval(
        "SELECT pg_get_constraintdef(c.oid)"
        " FROM pg_constraint c"
        " JOIN pg_class t ON t.oid = c.conrelid"
        " JOIN pg_namespace n ON n.oid = t.relnamespace"
        " WHERE n.nspname = 'fellowship' AND t.relname = 'report' AND c.conname = 'ck_report_reason'"
    )
    return bool(definition and "privacy_disclosure" in definition)


async def skip_unless_report_privacy_disclosure(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-196 widens ck_report_reason; skip until the human migration checklist is applied."""
    if await report_privacy_disclosure_check_present(session):
        return
    if close_on_skip:
        await session.close()
    pytest.skip(
        "ROO-196 privacy_disclosure reason CHECK constraint is not migrated yet (docs/migrations/roo-196-fellowship-report-privacy-reason-checklist.md)"
    )


async def skip_unless_prayer_lifecycle(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-246 reads and writes archived_at, from_status, and to_status; skip until the human migration checklist is applied."""
    count = await session.fetchval(
        "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'journal'"
        " AND (table_name, column_name) IN"
        " (('personal_prayers', 'archived_at'), ('personal_prayer_events', 'from_status'), ('personal_prayer_events', 'to_status'))"
    )
    if count == 3:
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-246 prayer lifecycle columns are not migrated yet (docs/migrations/roo-246-prayer-lifecycle-checklist.md)")


async def skip_unless_application_dismissal(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-324 reads and writes application.applicant_dismissed_at; skip until the human migration checklist is applied."""
    present = await session.fetchval(
        "SELECT EXISTS ("
        " SELECT 1 FROM information_schema.columns"
        " WHERE table_schema = 'fellowship' AND table_name = 'application' AND column_name = 'applicant_dismissed_at'"
        ")"
    )
    if present:
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-324 applicant_dismissed_at column is not migrated yet (docs/migrations/roo-324-application-dismissal-checklist.md)")


async def skip_unless_reflection_questions(session: Session, *, close_on_skip: bool = False) -> None:
    """ROO-447 normalizes Reflection questions and answers; skip until the human migration checklist is applied."""
    count = await session.fetchval(
        "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'devotion'"
        " AND table_name IN ('reflection_questions', 'reflection_question_translations', 'reflection_answers')"
    )
    if count == 3:
        return
    if close_on_skip:
        await session.close()
    pytest.skip("ROO-447 reflection tables are not migrated yet (docs/migrations/roo-447-reflection-questions-checklist.md)")
