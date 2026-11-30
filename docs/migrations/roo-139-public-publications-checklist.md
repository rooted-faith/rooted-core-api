# Human Alembic checklist — Public publication visibility (ROO-139)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `e3fe501edc90` (ROO-137).

## Status

**Revision generated:** `alembic/versions/2026_11_30_1057-59fa033ffd5c.py` (revises `e3fe501edc90`). Autogenerate produced exactly the column, both CHECKs, the partial index with its `postgresql_where`, and the table comment; the downgrade drops them in reverse order. Local round-trip (`upgrade` / `downgrade -1` / `upgrade`) succeeded; `alembic check` reported no new upgrade operations. Fellowship infrastructure and HTTP tests: 491 passed with none skipped. On a database without this revision, every publication read and write fails (the repository selects and inserts `fellowship.publication.visibility`), and the real-PostgreSQL publication tests skip with a pointer to this file.

## Goal

Mark each publication `internal` or `public` at publication time, so Owners and Admins can make Fellowship-wide Posts, Announcements, and Gatherings readable by anyone, and anonymous reads can list them cheaply. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md#public-reads-no-sign-in).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

Only `fellowship.publication` changes. No new tables, system settings, or data backfill: every existing row is `internal` through the server default.

1. **New column `visibility`** `VARCHAR(16) NOT NULL DEFAULT 'internal'`, comment `internal|public; fixed at publication; public allows anonymous reduced reads (ROO-139)`. Adding it with a constant default is a metadata-only change on PostgreSQL 11+ (no table rewrite).
2. **`ck_publication_visibility`**: `visibility IN ('internal', 'public')`.
3. **`ck_publication_public_eligible`**: `visibility = 'internal' OR (audience_scope = 'fellowship' AND kind IN ('post', 'announcement', 'gathering'))`. The database refuses a public Prayer request, Share, or Group-audience row even if the service rule were bypassed.
4. **Partial index `ix_publication_public_fellowship_id_created_at`** on `(fellowship_id, created_at)` `WHERE visibility = 'public' AND status = 'active' AND is_deleted = false`, for the anonymous list.
5. **Table comment** changes to `Fellowship Post, Share, Announcement, Prayer request, or Gathering; audience and visibility are fixed at publication (ADR 0017)`.

Reference DDL (what autogenerate should produce; comments omitted):

```sql
ALTER TABLE fellowship.publication ADD COLUMN visibility VARCHAR(16) DEFAULT 'internal' NOT NULL;
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_visibility CHECK (visibility IN ('internal', 'public'));
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_public_eligible
    CHECK (visibility = 'internal' OR (audience_scope = 'fellowship' AND kind IN ('post', 'announcement', 'gathering')));
CREATE INDEX ix_publication_public_fellowship_id_created_at ON fellowship.publication (fellowship_id, created_at)
    WHERE visibility = 'public' AND status = 'active' AND is_deleted = false;
```

Downgrade drops the index, both CHECKs, and the column (in that order), and restores the old table comment.

## Steps

1. `uv run alembic revision --autogenerate -m "fellowship publication visibility"` on top of `e3fe501edc90`.
2. Check the generated file contains the column, both CHECKs (autogenerate detects new CHECKs, see the ROO-133 env.py hook), the partial index with its `postgresql_where`, and the table comment; nothing else.
3. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
4. `uv run alembic check` reports no new upgrade operations.
5. `uv run pytest tests/infrastructure/persistence/repositories/fellowship tests/routers/apis/v1` passes with the publication repository tests running, not skipped.
6. Update the Status section above with the revision file name.
