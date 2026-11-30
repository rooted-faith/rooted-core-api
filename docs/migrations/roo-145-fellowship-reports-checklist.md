# Human Alembic checklist — Fellowship reports and platform moderation (ROO-145)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `3f610080f65a` (ROO-143).

## Status

**Revision generated:** `alembic/versions/2026_11_30_1325-67d8cf189e7f.py` (revises `3f610080f65a`). Autogenerate produced exactly the table with its four FKs, three CHECKs, four indexes (the unique one with its `postgresql_where`), the table comment, and the `status_changed_by_user_id` comment change; the downgrade reverses them. Local round-trip (`upgrade` / `downgrade -1` / `upgrade`) succeeded; `alembic check` reported no new upgrade operations. Report repository and HTTP tests: 19 passed with none skipped. On a database without this revision, `POST /api/v1/fellowships/{id}/publications/{id}/reports` and every `/admin/api/v1/support/fellowship-reports` route fail, and the real-PostgreSQL report tests skip with a pointer to this file. Every other route is unaffected.

Still to do per environment after deploy: step 6 (`sync-rbac`).

## Goal

Store Members' confidential reports on publications for the platform moderation queue. HTTP contract: [docs/api/fellowship-reports.md](../api/fellowship-reports.md).

## Schema changes (ORM in `portal/models/fellowship/report.py`)

1. **New table `fellowship.report`** (AuditMixin + DeletedMixin like other Fellowship tables), comment `Member reports on Fellowship publications for platform moderation (ROO-145); reporter identity is never shown to the author`.
   - `fellowship_id UUID NOT NULL`, `publication_id UUID NOT NULL`, with the composite FK `fk_report_publication_id_fellowship_id_publication` → `fellowship.publication (id, fellowship_id)` `ON DELETE CASCADE` (a report cannot point at another Fellowship's publication).
   - `reporter_user_id UUID NULL` → `app."user"(id)` `ON DELETE SET NULL`; `reporter_membership_id UUID NULL` → `fellowship.membership(id)` `ON DELETE SET NULL`.
   - `reason VARCHAR(32) NOT NULL`, `details TEXT NULL`, `status VARCHAR(16) NOT NULL DEFAULT 'open'`.
   - `reviewed_at TIMESTAMPTZ NULL`, `reviewed_by_admin_user_id UUID NULL` → `auth."user"(id)` `ON DELETE SET NULL`, `review_note TEXT NULL`.
2. **CHECKs**: `ck_report_reason` (`spam`, `harassment`, `hate`, `sexual_content`, `violence_or_harm`, `other`), `ck_report_status` (`open`, `dismissed`, `content_hidden`), `ck_report_reviewed_at_matches_status` (`(status = 'open') = (reviewed_at IS NULL)`).
3. **Indexes**: `uq_report_open_publication_reporter` UNIQUE on `(publication_id, reporter_user_id)` `WHERE status = 'open' AND is_deleted = false`; `ix_report_status_created_at` on `(status, created_at)`; `ix_report_publication_id`; `ix_report_reporter_user_id`.
4. **Column comment only** on `fellowship.publication.status_changed_by_user_id`: `Author who withdrew or Fellowship manager who hid; null when a platform Admin User hid it (the report records who)`. No data change.

No system settings and no backfill.

Reference DDL (what autogenerate should produce; audit columns and comments omitted):

```sql
CREATE TABLE fellowship.report (
    fellowship_id UUID NOT NULL,
    publication_id UUID NOT NULL,
    reporter_user_id UUID,
    reporter_membership_id UUID,
    reason VARCHAR(32) NOT NULL,
    details TEXT,
    status VARCHAR(16) DEFAULT 'open' NOT NULL,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    reviewed_by_admin_user_id UUID,
    review_note TEXT,
    id UUID DEFAULT uuidv7() NOT NULL,
    -- created_by_id, created_at, created_by, updated_by_id, updated_at, updated_by, delete_reason, is_deleted
    CONSTRAINT pk_report PRIMARY KEY (id),
    CONSTRAINT fk_report_publication_id_fellowship_id_publication FOREIGN KEY (publication_id, fellowship_id)
        REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT ck_report_reason CHECK (reason IN ('spam', 'harassment', 'hate', 'sexual_content', 'violence_or_harm', 'other')),
    CONSTRAINT ck_report_status CHECK (status IN ('open', 'dismissed', 'content_hidden')),
    CONSTRAINT ck_report_reviewed_at_matches_status CHECK ((status = 'open') = (reviewed_at IS NULL)),
    CONSTRAINT fk_report_reporter_user_id_user FOREIGN KEY (reporter_user_id) REFERENCES app."user" (id) ON DELETE SET NULL,
    CONSTRAINT fk_report_reporter_membership_id_membership FOREIGN KEY (reporter_membership_id) REFERENCES fellowship.membership (id) ON DELETE SET NULL,
    CONSTRAINT fk_report_reviewed_by_admin_user_id_user FOREIGN KEY (reviewed_by_admin_user_id) REFERENCES auth."user" (id) ON DELETE SET NULL
);
CREATE INDEX ix_report_status_created_at ON fellowship.report (status, created_at);
CREATE UNIQUE INDEX uq_report_open_publication_reporter ON fellowship.report (publication_id, reporter_user_id)
    WHERE status = 'open' AND is_deleted = false;
CREATE INDEX ix_report_publication_id ON fellowship.report (publication_id);
CREATE INDEX ix_report_reporter_user_id ON fellowship.report (reporter_user_id);
```

Downgrade drops the table (its indexes and constraints go with it) and restores the old `status_changed_by_user_id` comment (`Author who withdrew or manager who hid`).

## Retention note for ROO-148

The publication FK cascades: if account deletion hard-deletes a Post, Share, or Prayer request, its reports go with it. Reporter and reviewer links are `SET NULL`, so a report outlives the reporter's or reviewer's account. ROO-148 may revisit this.

## Steps

1. `uv run alembic revision --autogenerate -m "fellowship reports"` on top of `3f610080f65a`.
2. Check the generated file contains the table with all four FKs, the three CHECKs, the four indexes (the unique one with its `postgresql_where`), the table comment, and the `status_changed_by_user_id` comment change; nothing else.
3. `uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head`.
4. `uv run alembic check` reports no new upgrade operations.
5. `uv run pytest tests/infrastructure/persistence/repositories/fellowship/test_fellowship_report_repository.py tests/routers/apis/v1/test_fellowship_reports.py` passes with the repository tests running, not skipped.
6. Deploy, then run `uv run python -m portal.cli.main sync-rbac` in each environment (not `init-rbac`, which deletes roles; see [docs/operations/rbac-sync.md](../operations/rbac-sync.md)) so the `support:fellowship_report` resource, its permissions, and the menu entry exist ([docs/api/fellowship-reports.md](../api/fellowship-reports.md#admin-console-setup-permissions-and-menu)).
7. Update the Status section above with the revision file name.
