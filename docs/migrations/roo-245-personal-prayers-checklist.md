# Human Alembic checklist — Personal prayers (`journal.personal_prayers`, `journal.personal_prayer_events`, ROO-245)

Agents must **not** add, modify, or delete files under `alembic/`. The ORM models are on the feature branch; this delta needs a human-authored Alembic revision and database verification before ROO-245 is complete.

## Status

**Pending.** No revision yet. The repository tests skip until the tables exist.

Before the revision, the agent ran the four repository tests against both tables created from the ORM inside a rolled-back transaction on local PostgreSQL: 4 passed. That checks the SQL, not the migration.

## Goal

Persist a private prayer matter (original title/body, local creation date, status) and its dated history. ROO-245 writes only `followup` events. ROO-246 will add status-change kinds, archive state, and whole-prayer deletion to these tables.

## Schema changes (ORM already on branch)

The `journal` schema already exists (ROO-241) and is already in `ALLOWED_SCHEMAS`.

1. **Table** `journal.personal_prayers` (`PersonalPrayer`)
   - `id` `UUID` PK (`server_default=uuidv7()`)
   - `user_id` `UUID` NOT NULL FK → `app.user.id` `ON DELETE CASCADE`, indexed
   - `date` `DATE` NOT NULL
   - `title` `VARCHAR(200)` NOT NULL
   - `body` `TEXT` NOT NULL
   - `status` `VARCHAR(16)` NOT NULL, `server_default 'ongoing'`
   - CHECK `status` (named `ck_personal_prayers_status`): `status IN ('ongoing', 'answered', 'released')`
   - `created_at`, `updated_at` `TIMESTAMPTZ` NOT NULL (audit mixins)
2. **Table** `journal.personal_prayer_events` (`PersonalPrayerEvent`)
   - `id` `UUID` PK (`server_default=uuidv7()`)
   - `prayer_id` `UUID` NOT NULL FK → `journal.personal_prayers.id` `ON DELETE CASCADE`
   - `kind` `VARCHAR(32)` NOT NULL
   - `date` `DATE` NOT NULL
   - `body` `TEXT` NOT NULL
   - CHECK `kind` (named `ck_personal_prayer_events_kind`): `kind IN ('followup')`
   - `created_at`, `updated_at` `TIMESTAMPTZ` NOT NULL
   - Index `ix_personal_prayer_events_prayer_created` on `(prayer_id, created_at DESC, id DESC)`

## Suggested steps

1. Autogenerate from the feature branch:
   ```bash
   uv run alembic revision --autogenerate -m "add_journal_personal_prayers"
   ```
2. Review the revision:
   - `personal_prayers` is created before `personal_prayer_events`.
   - Both FKs have `ondelete="CASCADE"`; `user_id` targets `app.user.id`.
   - Both CHECK constraints and the `status` server default are present.
   - The events index has `created_at`, `id` descending.
   - Drop any unrelated autogenerate noise.
3. Apply and check:
   ```bash
   uv run alembic upgrade head
   uv run alembic check
   ```
4. Run the persistence tests and confirm 4 passed, none skipped:
   ```bash
   uv run pytest tests/infrastructure/persistence/repositories/journal/test_personal_prayer_repository.py -rs
   ```
5. Smoke check (optional): `POST /api/v1/journal/prayers` with `X-Timezone`, add/edit/delete a followup, then `GET` the prayer.

## Out of scope

- Editing `alembic/versions/**` in an agent turn
- Status-change events, archive, filters, and whole-prayer deletion (ROO-246)
