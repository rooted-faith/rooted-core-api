# Human Alembic checklist — Private Diary schema (`journal.diaries`, ROO-241)

Agents must **not** add, modify, or delete files under `alembic/`. The ORM model is on the feature branch; this delta requires a human-authored `alembic/env.py` schema allowlist update, an Alembic revision, and database verification before completion.

## Status

**Completed.** Human-authored revision `538a4c37c94d` (`alembic/versions/2026_12_14_2006-538a4c37c94d.py`) and the `"journal"` allowlist update in `alembic/env.py` have been generated, applied (`alembic upgrade head`), checked (`alembic check`), and verified against PostgreSQL (`tests/infrastructure/persistence/repositories/journal/test_diary_repository.py`: 3 passed).

## Goal

Persist private diary entries owned by an End user (`app.user`) in a dedicated `journal` schema, with `ON DELETE CASCADE` for whole-account deletion and a descending composite index supporting diary listing and the upcoming mixed Journal timeline (ROO-242).

## Schema changes (ORM already on branch)

1. **Schema** `journal` (new).
   - Add `"journal"` to `ALLOWED_SCHEMAS` in `alembic/env.py` before running autogenerate.
   - Ensure the revision runs `op.execute("CREATE SCHEMA IF NOT EXISTS journal")` in `upgrade()` (and `op.execute("DROP SCHEMA IF EXISTS journal")` in `downgrade()` if appropriate for a clean rollback).
2. **Table** `journal.diaries` (`portal/models/journal/diary.py`)
   - `id` `UUID` PK (`server_default=sa.text("uuidv7()")`)
   - `user_id` `UUID` NOT NULL FK → `app.user.id` `ON DELETE CASCADE`, indexed
   - `date` `DATE` NOT NULL, indexed
   - `title` `VARCHAR(200)` NOT NULL
   - `body` `TEXT` NOT NULL
   - `created_at` `TIMESTAMPTZ` NOT NULL (`AuditCreatedAtMixin`)
   - `updated_at` `TIMESTAMPTZ` NOT NULL (`AuditUpdatedAtMixin`)
   - Composite index `ix_diaries_user_date_created` on `(user_id, date DESC, created_at DESC, id DESC)`

## Suggested steps

0. **Allow the new schema** in `alembic/env.py` (required before autogenerate):
   - Add `"journal"` to `ALLOWED_SCHEMAS`.
1. **Autogenerate** from the feature branch:
   ```bash
   uv run alembic revision --autogenerate -m "add_journal_diaries"
   ```
2. **Review the revision:**
   - Add `op.execute("CREATE SCHEMA IF NOT EXISTS journal")` before `op.create_table("diaries", ..., schema="journal")`.
   - Confirm `user_id` FK has `ondelete="CASCADE"` targeting `app.user.id`.
   - Confirm `ix_diaries_user_date_created` includes `user_id`, `date DESC`, `created_at DESC`, `id DESC`.
   - Drop any unrelated autogenerate noise.
3. **Apply to an isolated/local PostgreSQL database:**
   ```bash
   uv run alembic upgrade head
   ```
4. **Run persistence verification tests:**
   ```bash
   uv run pytest tests/infrastructure/persistence/repositories/journal/test_diary_repository.py
   ```
   Confirm all 3 tests pass (not skipped): CRUD + timestamp separation, descending ordering + two-user isolation, and `app.user` deletion cascade.
5. **Smoke check (optional):**
   - `POST /api/v1/journal/diaries` with `X-Timezone: Asia/Taipei`
   - `GET /api/v1/journal/diaries`, `PATCH /api/v1/journal/diaries/{id}`, `DELETE /api/v1/journal/diaries/{id}`

## Out of scope

- Editing `alembic/versions/**` in an agent turn
- Mixed Journal timeline / search endpoints (ROO-242)
- Personal prayers / followups / status history tables (ROO-245 / ROO-246)
