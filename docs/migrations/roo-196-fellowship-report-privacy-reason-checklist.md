# Human Alembic checklist — Fellowship report privacy disclosure reason (ROO-196)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `71673debb762` (ROO-192).

## Status

**Revision generated:** `alembic/versions/2026_12_01_1812-51694b1d64c9.py` (`51694b1d64c9`, revises `71673debb762`).

Validated locally: `upgrade head` → `downgrade -1` → `upgrade head` succeeded. `alembic check` reported no new upgrade operations. Fellowship report, schema, and contract tests: 257 passed, 74 skipped (all 5 real-PostgreSQL report repository tests passed, none skipped).

Staging apply remains with [ROO-153](https://linear.app/jayhsia/issue/ROO-153/author-and-apply-fellowship-database-migrations-in-staging).

## Goal

Allow `privacy_disclosure` as a distinct `fellowship.report.reason` value alongside the six existing reasons. HTTP contract: [docs/api/fellowship-reports.md](../api/fellowship-reports.md#report-a-publication).

## Schema changes (ORM in `portal/models/fellowship/report.py`)

1. **CHECK constraint** `ck_report_reason` on `fellowship.report`:
   - Before: `reason IN ('spam', 'harassment', 'hate', 'sexual_content', 'violence_or_harm', 'other')`
   - After: `reason IN ('spam', 'harassment', 'hate', 'sexual_content', 'violence_or_harm', 'privacy_disclosure', 'other')`
2. **Column comment** on `fellowship.report.reason`:
   - `spam|harassment|hate|sexual_content|violence_or_harm|privacy_disclosure|other`

No column type, nullability, FK, index, or data changes. `reason` is already `VARCHAR(32) NOT NULL`, and `'privacy_disclosure'` is 18 characters.

`alembic/env.py` (`RootedPostgresqlImpl.compare_check_constraint`, added in ROO-133) compares CHECK literal sets, so `alembic revision --autogenerate` detects the widened `ck_report_reason` and emits drop + create.

Reference DDL:

```sql
ALTER TABLE fellowship.report
    DROP CONSTRAINT ck_report_reason;
ALTER TABLE fellowship.report
    ADD CONSTRAINT ck_report_reason CHECK (
        reason IN ('spam', 'harassment', 'hate', 'sexual_content', 'violence_or_harm', 'privacy_disclosure', 'other')
    );
COMMENT ON COLUMN fellowship.report.reason IS
    'spam|harassment|hate|sexual_content|violence_or_harm|privacy_disclosure|other';
```

Downgrade drops the widened `ck_report_reason`, restores the 6-value CHECK constraint, and restores the previous column comment. (Downgrade will fail if any existing row already has `reason = 'privacy_disclosure'`.)

## Suggested steps

1. `uv run alembic revision --autogenerate -m "fellowship report privacy disclosure reason"` on top of `71673debb762`.
2. Review the generated file: it should only drop/recreate `ck_report_reason` with `privacy_disclosure` added and update the `fellowship.report.reason` column comment; nothing else.
3. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
4. `uv run alembic check` reports no new upgrade operations.
5. Run Fellowship report and contract tests with the PostgreSQL test running (not skipped):
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship/test_fellowship_report_repository.py tests/routers/apis/v1/test_fellowship_reports.py tests/models/fellowship/test_fellowship_schema.py tests/contracts/test_fellowship_prototype_gap_fixtures.py -q`
6. Update the Status section above with the revision file name.

## Deployment order

1. Apply this migration before deploying ROO-196 code (safe and backward-compatible: widening a CHECK constraint does not break older code or existing rows).
2. Deploy ROO-196.
3. No backfill and no RBAC sync required.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Reporting comments or un-hiding
- Automatic hiding or punishment on report submission
