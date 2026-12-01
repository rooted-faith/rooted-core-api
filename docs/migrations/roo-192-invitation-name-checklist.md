# Human Alembic checklist — Invitation names (ROO-192)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `fb7e0af41d3b` (ROO-191).

## Status

**Revision generated:** `alembic/versions/2026_12_01_1252-71673debb762.py` (`71673debb762`, revises `fb7e0af41d3b`).

Validated locally: `upgrade head` → `downgrade -1` → `upgrade head` succeeded. `alembic check` reported no new upgrade operations. Fellowship admission tests: 271 passed, 74 skipped (none skipped for missing `name`).

Staging apply remains with [ROO-153](https://linear.app/jayhsia/issue/ROO-153/author-and-apply-fellowship-database-migrations-in-staging).

## Goal

Persist a required internal label on reusable Fellowship invitations. HTTP contract: [docs/api/fellowship-admission.md](../api/fellowship-admission.md#invitation-routes-owneradmin).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

1. **Column** `fellowship.invitation.name`
   - Type: `VARCHAR(40)` / `sa.String(40)`
   - Nullable: `false` (no server default)
   - Comment: internal label for Owners/Admins; 1–40 after trim (ROO-192)
   - **No backfill.** Unnamed development and staging invitations were deleted (product decision, 2026-11-30). If any unnamed row appears, the migration must **fail** instead of inventing a name.

No other table or constraint changes. Token uniqueness, admission_policy / validity CHECKs, and expiry rules are unchanged.

Reference DDL:

```sql
ALTER TABLE fellowship.invitation
    ADD COLUMN name VARCHAR(40) NOT NULL;
COMMENT ON COLUMN fellowship.invitation.name IS
    'Internal label for Owners/Admins; 1–40 after trim (ROO-192)';
```

PostgreSQL rejects `ADD COLUMN … NOT NULL` without a default when the table already has rows. Confirm `SELECT COUNT(*) FROM fellowship.invitation` is `0` (or every row already has a planned name) before applying; otherwise stop and clear unnamed rows rather than inventing labels.

## Suggested steps

1. Confirm no unnamed invitation rows in the target database.
2. `uv run alembic revision --autogenerate -m "invitation name"` on top of `fb7e0af41d3b`.
3. Review the revision. It should add only `name` (`String(40)` NOT NULL + comment). The downgrade drops the column.
4. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
5. `uv run alembic check` reports no new upgrade operations.
6. Run Fellowship admission tests:
   `uv run pytest tests/routers/apis/v1/test_fellowship_admission.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_repository.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_concurrency.py tests/models/fellowship/test_fellowship_schema.py tests/contracts/test_fellowship_prototype_gap_fixtures.py -q`

## Deployment order

1. Apply this migration before deploying ROO-192 code.
2. Deploy ROO-192.
3. No data backfill. No rename route.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Invitation rename after issue
- Invitee preview carrying `name`
- Homepage counts / capacity / `myGroup` (ROO-195)
