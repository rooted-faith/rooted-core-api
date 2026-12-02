# Human Alembic checklist — Invitation management revision (ROO-221)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `51694b1d64c9` (current `main` head when ROO-221 branched).

## Goal

Support unnamed invitations, cumulative admission `usage_count`, and one active permanent invitation per Fellowship admission policy. HTTP contract: [docs/api/fellowship-invitation-management-revision.md](../api/fellowship-invitation-management-revision.md).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

1. **Column** `fellowship.invitation.name`
   - Change nullability to **nullable** (`ALTER … DROP NOT NULL`)
   - Keep `VARCHAR(40)`
   - Do **not** drop the column; legacy names remain during transition

2. **Column** `fellowship.invitation.usage_count`
   - Type: `INTEGER` / `sa.Integer`
   - Nullable: `false`
   - Server default: `0`
   - Check: `usage_count >= 0`
   - Comment: cumulative successful admissions; never decreases

3. **Partial unique index** `uq_invitation_active_permanent_policy`
   - Unique on `(fellowship_id, admission_policy)`
   - Predicate: `validity = 'permanent' AND revoked_at IS NULL AND is_deleted = false`

Reference DDL:

```sql
ALTER TABLE fellowship.invitation
    ALTER COLUMN name DROP NOT NULL;
COMMENT ON COLUMN fellowship.invitation.name IS
    'Optional legacy internal label; omitted for unnamed invitations (ROO-221)';

ALTER TABLE fellowship.invitation
    ADD COLUMN usage_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE fellowship.invitation
    ADD CONSTRAINT ck_invitation_usage_count_nonnegative CHECK (usage_count >= 0);
COMMENT ON COLUMN fellowship.invitation.usage_count IS
    'Cumulative successful admissions attributed to this invitation; never decreases';

CREATE UNIQUE INDEX uq_invitation_active_permanent_policy
    ON fellowship.invitation (fellowship_id, admission_policy)
    WHERE validity = 'permanent' AND revoked_at IS NULL AND is_deleted = false;
```

## Pre-migration inventory (required)

Run before creating or applying the unique index. Do **not** silently revoke distributed links.

### Active permanent duplicates

```sql
SELECT fellowship_id, admission_policy, count(*) AS active_permanent_count,
       array_agg(id ORDER BY created_at, id) AS invitation_ids
  FROM fellowship.invitation
 WHERE validity = 'permanent'
   AND revoked_at IS NULL
   AND is_deleted = false
 GROUP BY fellowship_id, admission_policy
HAVING count(*) > 1;
```

**Resolution policy:** for each duplicate group, an operator chooses which invitation remains active and revokes the others through the product/API (or an explicit one-off script that records the choice). Applying the unique index must fail loudly if duplicates remain.

### Historical admission attribution

Successful admissions are **not** reconstructible from current membership alone (departures, re-joins, and missing invitation linkage). Approved applications retain `invitation_id` when present; direct joins have no historical admission ledger before this revision.

**Counting start / backfill policy:**

- Initialize `usage_count = 0` for every existing invitation via the column default.
- Do **not** fabricate totals from current `fellowship.membership` counts.
- Do **not** backfill from application row totals (pending/rejected/cancelled must not count).
- Counting begins when ROO-221 code is deployed with this migration applied; historical admissions before that point remain uncounted.

Document inventory results (duplicate rows found/resolved, confirmation of zero backfill) in the staging migration ticket (ROO-153) before production apply.

## Suggested steps

1. Run the duplicate inventory SQL; resolve every conflict explicitly.
2. Confirm the backfill policy above (zeros only).
3. `uv run alembic revision --autogenerate -m "invitation management revision"` on top of `51694b1d64c9` (or whatever head is current).
4. Review the revision: nullable `name`, add `usage_count` + nonnegative check, add partial unique index. Downgrade reverses those operations.
5. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
6. `uv run alembic check` reports no new upgrade operations.
7. Run Fellowship admission tests:
   `uv run pytest tests/routers/apis/v1/test_fellowship_admission.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_repository.py tests/infrastructure/persistence/repositories/fellowship/test_fellowship_admission_concurrency.py tests/models/fellowship/test_fellowship_schema.py tests/contracts/test_fellowship_prototype_gap_fixtures.py -q`

## Deployment order

1. Inventory and resolve permanent duplicates in the target database.
2. Apply this migration before deploying ROO-221 application code.
3. Deploy ROO-221.
4. No fabricated historical usage backfill.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Production database migration or deployment authorization
- App/UI work (ROO-222) and rooted-docs sync (ROO-223)
- Silently revoking active invitation tokens
