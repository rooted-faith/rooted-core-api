# Human Alembic checklist — Prayer status history and archive (ROO-246)

Agents must **not** add, modify, or delete files under `alembic/`. The ORM models are on the feature branch; this delta is covered by a human-authored Alembic revision on top of `c8aeb5f9b82e` (ROO-245).

## Status

**Completed.** Human-authored revision `817e63460897` (`alembic/versions/2026_12_15_1239-817e63460897.py`, revises `c8aeb5f9b82e`) matches the reference DDL below and touches no other table. On the local development database it upgraded, downgraded, and upgraded again cleanly, and `alembic check` then reported no new upgrade operations. `uv run pytest tests/infrastructure/persistence/repositories/journal` passed there (29 passed, none skipped).

## Goal

Store dated status transitions and archive/restore events in the existing prayer history, and an archive flag separate from status. Whole-prayer deletion needs no schema change: events already cascade from their prayer. HTTP contract: [docs/api/journal-prayers.md](../api/journal-prayers.md).

## Schema changes (ORM in `portal/models/journal/personal_prayer.py`)

1. **Table** `journal.personal_prayers`
   - Add `archived_at` `TIMESTAMPTZ` NULL
2. **Table** `journal.personal_prayer_events`
   - Add `from_status` and `to_status` `VARCHAR(16)` NULL
   - `body` becomes NULL-able (a status change may have no explanation)
   - Replace CHECK `ck_personal_prayer_events_kind` to add `status_change`, `archive`, `restore`
   - Add CHECKs `ck_personal_prayer_events_followup_body`, `_from_status`, `_to_status`, `_transition`

No backfill: existing rows are `followup` events with a body and satisfy every new CHECK. No new index.

Reference DDL:

```sql
ALTER TABLE journal.personal_prayers ADD COLUMN archived_at TIMESTAMPTZ;
COMMENT ON COLUMN journal.personal_prayers.archived_at IS 'Set while archived (read-only); separate from status';

ALTER TABLE journal.personal_prayer_events ADD COLUMN from_status VARCHAR(16);
ALTER TABLE journal.personal_prayer_events ADD COLUMN to_status VARCHAR(16);
ALTER TABLE journal.personal_prayer_events ALTER COLUMN body DROP NOT NULL;
COMMENT ON COLUMN journal.personal_prayer_events.from_status IS 'status_change only';
COMMENT ON COLUMN journal.personal_prayer_events.to_status IS 'status_change only';
COMMENT ON COLUMN journal.personal_prayer_events.body IS 'Followup text, or the optional explanation of a status change';

ALTER TABLE journal.personal_prayer_events DROP CONSTRAINT ck_personal_prayer_events_kind;
ALTER TABLE journal.personal_prayer_events
    ADD CONSTRAINT ck_personal_prayer_events_kind CHECK (kind IN ('followup', 'status_change', 'archive', 'restore')),
    ADD CONSTRAINT ck_personal_prayer_events_followup_body CHECK (kind <> 'followup' OR body IS NOT NULL),
    ADD CONSTRAINT ck_personal_prayer_events_from_status CHECK (from_status IN ('ongoing', 'answered', 'released')),
    ADD CONSTRAINT ck_personal_prayer_events_to_status CHECK (to_status IN ('ongoing', 'answered', 'released')),
    ADD CONSTRAINT ck_personal_prayer_events_transition CHECK (
        CASE WHEN kind = 'status_change' THEN from_status IS NOT NULL AND to_status IS NOT NULL AND from_status <> to_status
             ELSE from_status IS NULL AND to_status IS NULL END
    );
```

Downgrade reverses these steps. It fails while any row has a new `kind` or a NULL `body`; delete those events first if a downgrade is needed.

## Suggested steps

1. Autogenerate from the feature branch:
   ```bash
   uv run alembic revision --autogenerate -m "add_prayer_status_history_and_archive"
   ```
2. Review the revision: it should contain only the changes above. Drop unrelated noise, such as a comment change on `fellowship.invitation.name` (ROO-221 drift that predates this ticket).
3. Apply and check:
   ```bash
   uv run alembic upgrade head
   uv run alembic downgrade -1
   uv run alembic upgrade head
   uv run alembic check
   ```
4. Run the persistence tests and confirm none of the prayer tests are skipped:
   ```bash
   uv run pytest tests/infrastructure/persistence/repositories/journal -rs
   ```
5. Update the Status section above with the revision file name.

## Deployment order

Apply this migration before deploying ROO-246 code. It does not break ROO-245 code.

## Out of scope

- Editing `alembic/versions/**` in an agent turn
- Weekly/monthly review reads of these events (ROO-248)
