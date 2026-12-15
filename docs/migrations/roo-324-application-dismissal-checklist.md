# Human Alembic checklist — Dismissed application results (ROO-324)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta is covered by a human-authored revision on top of `817e63460897` (ROO-246).

## Status

**Revision generated:** `alembic/versions/2026_12_15_1542-ae4084193aa2.py` (`ae4084193aa2`, revises `817e63460897`). It matches the reference DDL below and touches no other table.

On the local development database it upgraded, downgraded, and upgraded again cleanly, and `alembic check` then reported no new upgrade operations. The admission tests in step 4 passed there (95 passed, none skipped).

Applying it to shared environments belongs to [ROO-329](https://linear.app/jayhsia/issue/ROO-329/apply-applicant-state-migrations-and-deploy-the-fellowship-apis).

## Goal

Remember, per application attempt, that the applicant removed a rejected result from their own list. HTTP contract: [docs/api/fellowship-admission.md](../api/fellowship-admission.md#dismiss-a-rejected-result).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

**Table** `fellowship.application`

1. Add `applicant_dismissed_at` `TIMESTAMPTZ` NULL, no default
2. Add CHECK `ck_application_dismissed_only_when_rejected`

No backfill: existing rejected results stay visible until their applicant dismisses them. No new index: the applicant list already reads by `user_id`.

Reference DDL:

```sql
ALTER TABLE fellowship.application ADD COLUMN applicant_dismissed_at TIMESTAMPTZ;
COMMENT ON COLUMN fellowship.application.applicant_dismissed_at IS
    'When the applicant removed this rejected result from their own view; null while shown (ROO-324)';
ALTER TABLE fellowship.application
    ADD CONSTRAINT ck_application_dismissed_only_when_rejected
    CHECK (applicant_dismissed_at IS NULL OR status = 'rejected');
```

Downgrade drops the CHECK and the column. Every stored dismissal is lost, so removed results show again.

## Suggested steps

1. Autogenerate from the feature branch:
   ```bash
   uv run alembic revision --autogenerate -m "add_application_applicant_dismissed_at"
   ```
2. Review the revision: it should contain only the column and the CHECK. Drop the unrelated comment change on `fellowship.invitation.name`.
3. Apply and check:
   ```bash
   uv run alembic upgrade head
   uv run alembic downgrade -1
   uv run alembic upgrade head
   uv run alembic check
   ```
4. Run the admission tests and confirm none are skipped for ROO-324:
   ```bash
   uv run pytest tests/routers/apis/v1/test_fellowship_admission.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_repository.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_concurrency.py -rs
   ```
5. Update the Status section above with the revision file name.

## Compatibility and deployment order

| Code | Database | Result |
| --- | --- | --- |
| Before ROO-324 | Migrated | Works. The column is ignored |
| ROO-324 | Not migrated | `GET /api/v1/fellowship-applications`, and dismissing a rejected result, fail with `500`. Other admission routes work |
| ROO-324 | Migrated | Works |

1. Apply this migration **before** deploying ROO-324 code.
2. Deploy ROO-324.
3. Release the App's Remove result action (ROO-327) only after that deployment.

To roll back, redeploy the older code and keep the column. Dismissed results show again while the older code runs, and are hidden again once ROO-324 is back.

## Out of scope

- Editing `alembic/versions/**` in an agent turn
- Resolving notifications against dismissed results (ROO-326)
