# Human Alembic checklist — Fellowship description (ROO-191)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `67d8cf189e7f` (ROO-145).

## Status

**Pending human revision.** ORM column is on the feature branch. Autogenerate and apply before deploying ROO-191 code that selects `fellowship.fellowship.description`.

Local validation used a manual `ALTER TABLE` (not an Alembic revision) so repository tests could exercise the select/insert paths. CI and other databases will **skip** those tests until this checklist's revision exists (`skip_unless_fellowship_description`).

## Goal

Persist an optional Fellowship introduction/description. HTTP contract: [docs/api/fellowship-prototype-gaps.md](../api/fellowship-prototype-gaps.md#fellowship-settings-and-description-roo-191).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

1. **Column** `fellowship.fellowship.description`
   - Type: `TEXT` / `sa.Text`
   - Nullable: `true` (no server default)
   - Comment: optional introduction; null when unset or cleared
   - No backfill: existing rows read as `null`

No other table or constraint changes. Discoverability and name columns are unchanged (`name` stays `String(100)` so longer pre-ROO-191 names still read; new writes validate 1–30 after trim in the application layer).

Reference DDL:

```sql
ALTER TABLE fellowship.fellowship
    ADD COLUMN description TEXT;
COMMENT ON COLUMN fellowship.fellowship.description IS
    'Optional introduction; null when unset or cleared (ROO-191)';
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "fellowship description"` on top of `67d8cf189e7f`.
2. Review the revision. It should add only `description` (nullable text + comment). The downgrade drops the column.
3. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
4. `uv run alembic check` reports no new upgrade operations.
5. Run Fellowship tests:
   `uv run pytest tests/application/fellowship tests/routers/apis/v1/test_fellowship.py tests/routers/apis/v1/test_fellowship_admission.py tests/models/fellowship tests/contracts/test_fellowship_prototype_gap_fixtures.py -q`

## Deployment order

1. Apply this migration before deploying ROO-191 code.
2. Deploy ROO-191.
3. No data backfill. Changing discoverability never alters publication visibility and does not implement search.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Homepage counts / capacity / `myGroup` (ROO-195)
- Invitation `name` (ROO-192)
- Public search or discovery
