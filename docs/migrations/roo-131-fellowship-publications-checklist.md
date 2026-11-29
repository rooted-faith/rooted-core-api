# Human Alembic checklist — Fellowship publications and audiences (ROO-131)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision.

## Status

**Revision generated:** `alembic/versions/2026_11_29_1517-1578514860db.py` (revises `d6e9461be9e8`). On the local database it upgraded, downgraded, and upgraded again cleanly, and `alembic check` reported no new upgrade operations. All 64 real-PostgreSQL Fellowship tests passed there, none skipped, and the full suite passed. The publication routes fail on any database without this revision, and `tests/infrastructure/persistence/repositories/fellowship/test_fellowship_publication_repository.py` skips there.

The first autogenerate run named the publication composite FK with 70 characters, over PostgreSQL's 63-character limit. The ORM now names it explicitly (`fk_publication_audience_group_publication_id_fellowship_id`), and the revision was regenerated.

## Goal

Persist Posts, Shares, and Announcements with an explicit, fixed audience. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

The `fellowship` schema and `ALLOWED_SCHEMAS` entry already exist (ROO-123). No existing table changes.

1. **New table** `fellowship.publication` (audit + soft-delete mixins). One row per Post, Share, or Announcement. Prayer requests and Gatherings will add kinds to this table later.
   - `fellowship_id` FK → `fellowship.fellowship` ON DELETE CASCADE
   - `kind` CHECK `post | share | announcement`
   - `author_user_id` FK → `app.user` ON DELETE SET NULL, nullable (account deletion keeps Announcements with no author, ROO-148), indexed
   - `author_membership_id` FK → `fellowship.membership` ON DELETE SET NULL, nullable. Own-content rights (author view, edit, withdraw) follow this membership, not the person: leaving and rejoining creates a new membership, so old publications are no longer the rejoiner's own.
   - `title` `String(120)` NULL; `body` TEXT NOT NULL
   - `lesson_date` DATE NULL, CHECK `ck_publication_lesson_date_share_only`
   - `audience_scope` CHECK `fellowship | groups`
   - `status` CHECK `active | hidden | withdrawn`, default `active`
   - `edited_at`, `pinned_at` (CHECK `ck_publication_pinned_announcement_only`), `pinned_by_user_id`, `status_changed_at`, `status_changed_by_user_id` (user FKs ON DELETE SET NULL)
   - Unique `uq_publication_id_fellowship_id` on `(id, fellowship_id)`, the target of the composite FK below
   - Index `ix_publication_fellowship_id_kind_created_at` for the list routes
2. **New table** `fellowship.publication_audience_group` (audit mixin only; rows are never edited). One row per Group of a `groups` audience.
   - Composite FK `(publication_id, fellowship_id)` → `fellowship.publication (id, fellowship_id)` ON DELETE CASCADE
   - Composite FK `(group_id, fellowship_id)` → `fellowship."group" (id, fellowship_id)` ON DELETE CASCADE
   - Together the two FKs mean **the database refuses an audience Group from another Fellowship**.
   - Unique `(publication_id, group_id)`; index on `group_id`

Why the Group FK cascades: Groups are archived, never deleted on their own. The cascade only matters when a whole Fellowship row is purged (it cascades to both the Group and the publication in one statement). Without it, PostgreSQL refuses that delete.

No new system settings.

Reference DDL (what was applied to the validation database):

```sql
CREATE TABLE fellowship.publication (
    fellowship_id UUID NOT NULL,
    kind VARCHAR(32) NOT NULL,
    author_user_id UUID,
    author_membership_id UUID,
    title VARCHAR(120),
    body TEXT NOT NULL,
    lesson_date DATE,
    audience_scope VARCHAR(16) NOT NULL,
    status VARCHAR(16) DEFAULT 'active' NOT NULL,
    edited_at TIMESTAMP WITH TIME ZONE,
    pinned_at TIMESTAMP WITH TIME ZONE,
    pinned_by_user_id UUID,
    status_changed_at TIMESTAMP WITH TIME ZONE,
    status_changed_by_user_id UUID,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    delete_reason VARCHAR(64),
    is_deleted BOOLEAN DEFAULT false NOT NULL,
    CONSTRAINT pk_publication PRIMARY KEY (id),
    CONSTRAINT ck_publication_kind CHECK (kind IN ('post', 'share', 'announcement')),
    CONSTRAINT ck_publication_audience_scope CHECK (audience_scope IN ('fellowship', 'groups')),
    CONSTRAINT ck_publication_status CHECK (status IN ('active', 'hidden', 'withdrawn')),
    CONSTRAINT ck_publication_lesson_date_share_only CHECK (kind = 'share' OR lesson_date IS NULL),
    CONSTRAINT ck_publication_pinned_announcement_only CHECK (kind = 'announcement' OR pinned_at IS NULL),
    CONSTRAINT uq_publication_id_fellowship_id UNIQUE (id, fellowship_id),
    CONSTRAINT fk_publication_fellowship_id_fellowship FOREIGN KEY(fellowship_id) REFERENCES fellowship.fellowship (id) ON DELETE CASCADE,
    CONSTRAINT fk_publication_author_user_id_user FOREIGN KEY(author_user_id) REFERENCES app."user" (id) ON DELETE SET NULL,
    CONSTRAINT fk_publication_author_membership_id_membership FOREIGN KEY(author_membership_id) REFERENCES fellowship.membership (id) ON DELETE SET NULL,
    CONSTRAINT fk_publication_pinned_by_user_id_user FOREIGN KEY(pinned_by_user_id) REFERENCES app."user" (id) ON DELETE SET NULL,
    CONSTRAINT fk_publication_status_changed_by_user_id_user FOREIGN KEY(status_changed_by_user_id) REFERENCES app."user" (id) ON DELETE SET NULL
);
CREATE INDEX ix_publication_author_user_id ON fellowship.publication (author_user_id);
CREATE INDEX ix_publication_fellowship_id_kind_created_at ON fellowship.publication (fellowship_id, kind, created_at);
CREATE TABLE fellowship.publication_audience_group (
    publication_id UUID NOT NULL,
    fellowship_id UUID NOT NULL,
    group_id UUID NOT NULL,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    CONSTRAINT pk_publication_audience_group PRIMARY KEY (id),
    CONSTRAINT fk_publication_audience_group_publication_id_fellowship_id FOREIGN KEY(publication_id, fellowship_id) REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT fk_publication_audience_group_group_id_fellowship_id_group FOREIGN KEY(group_id, fellowship_id) REFERENCES fellowship."group" (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT uq_publication_audience_group_publication_id_group_id UNIQUE (publication_id, group_id)
);
CREATE INDEX ix_publication_audience_group_group_id ON fellowship.publication_audience_group (group_id);
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_publication_and_audience_group"`
2. Review the revision. It should create both tables with every CHECK, the two unique constraints, both composite FKs (both `ON DELETE CASCADE`), and the three indexes. The downgrade drops `publication_audience_group` before `publication`.
3. Apply to an isolated validation database: `uv run alembic upgrade head`, then `uv run alembic check` (only comment differences, if any, should remain).
4. Run the real-database tests. They **skip** until the tables exist, so CI does not prove the list SQL before this migration lands:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q`
5. Smoke with End users A (Owner), B (Group Leader of Group G), C (Member of G), D (Unassigned):
   - C: `POST /api/v1/fellowships/{id}/publications` `{"kind": "share", "body": "…", "lesson_date": "2026-11-28", "audience": {"scope": "groups", "group_ids": ["<G>"]}}` → `201`, `audience.visibleToManagers: true`
   - D: `GET …/publications/<that id>` → `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`; A and B → `200`
   - C: `POST …/publications` `{"kind": "announcement", …}` → `403 FELLOWSHIP_PERMISSION_DENIED`
   - B: `POST …/publications/<id>/hide` → `204`; C still reads it with `status: "hidden"`
   - A: announcement to the whole Fellowship, then `PUT …/publications/<id>/pin` → first in `GET …/publications`

## Deployment order

1. Apply this migration before deploying ROO-131 code.
2. Deploy ROO-131.
3. Do not claim comments, Prayer requests, Gatherings, public reads, reports, or Announcement notifications are live (ROO-133, ROO-135, ROO-139, ROO-145, ROO-150).

## For later tickets

- New kinds (Prayer request, Gatherings) extend `ck_publication_kind`; this needs a migration that drops and recreates that CHECK.
- Comments must take the same read rule (`portal/domain/fellowship/publication_policies.py`). The author's own-content path after a transfer must not open the old Group's comment thread.
- Public visibility (ROO-139) needs a new column; it is not `audience_scope`.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
