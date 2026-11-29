# Human Alembic checklist — Fellowship Groups and Group affiliation (ROO-127)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision.

## Status

**Revision generated:** `alembic/versions/2026_11_28_2244-d6e9461be9e8.py` (revises `6c9b8ff1abf6`). On a fresh validation database it upgraded, downgraded, and upgraded again cleanly. Alembic `compare_metadata` showed no non-comment difference from the ORM, and the full suite passed there, with no real-PostgreSQL test skipped. The Group and role routes fail on any database without this revision, and the tests in `tests/infrastructure/persistence/repositories/fellowship/test_fellowship_group_concurrency.py` skip there.

The agent checked the delta on a throwaway database (`alembic upgrade head` on `6c9b8ff1abf6`, then the SQL below). Alembic `compare_metadata` against the ORM then showed only column/table comment differences in the `fellowship` schema, and all real-PostgreSQL tests passed there.

## Goal

Persist Groups inside a Fellowship and each member's single current Group. HTTP contract: [docs/api/fellowship-groups.md](../api/fellowship-groups.md).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

The `fellowship` schema and `ALLOWED_SCHEMAS` entry already exist (ROO-123).

1. **New table** `fellowship."group"` (audit + soft-delete mixins: `id uuidv7()`, `created_*`, `updated_*`, `delete_reason`, `is_deleted`). `group` is a reserved word; SQLAlchemy quotes it, and raw SQL must too.
   - `fellowship_id` UUID NOT NULL FK → `fellowship.fellowship.id` ON DELETE CASCADE, indexed (`ix_group_fellowship_id`)
   - `name` `String(100)` NOT NULL (not unique: reorganization creates new Groups before archiving old ones)
   - `archived_at` timestamptz NULL (written by ROO-129 archival)
   - Unique constraint `uq_group_id_fellowship_id` on `(id, fellowship_id)`, the target of the composite FK below
2. **Alter** `fellowship.membership`
   - Add `group_id` UUID NULL, indexed (`ix_membership_group_id`). Null = Unassigned Member. Existing rows stay null, which is correct: no Groups exist yet.
   - Composite FK `fk_membership_group_id_fellowship_id_group`: `(group_id, fellowship_id)` → `fellowship."group" (id, fellowship_id)`, no ON DELETE action. The database refuses a membership pointing at another Fellowship's Group.
   - CHECK `ck_membership_group_leader_has_group`: `role <> 'group_leader' OR group_id IS NOT NULL`. Existing rows pass: admission only ever wrote `owner` and `member`.

One column per membership means **one Group per person per Fellowship** holds structurally.

No new system settings: Group capacity reads `fellowship.max_group_members` (default 15, seeded by ROO-123).

Reference DDL (what was applied to the validation database):

```sql
CREATE TABLE fellowship."group" (
    fellowship_id UUID NOT NULL,
    name VARCHAR(100) NOT NULL,
    archived_at TIMESTAMP WITH TIME ZONE,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    delete_reason VARCHAR(64),
    is_deleted BOOLEAN DEFAULT false NOT NULL,
    CONSTRAINT pk_group PRIMARY KEY (id),
    CONSTRAINT uq_group_id_fellowship_id UNIQUE (id, fellowship_id),
    CONSTRAINT fk_group_fellowship_id_fellowship FOREIGN KEY (fellowship_id) REFERENCES fellowship.fellowship (id) ON DELETE CASCADE
);
CREATE INDEX ix_group_fellowship_id ON fellowship."group" (fellowship_id);
ALTER TABLE fellowship.membership ADD COLUMN group_id UUID;
ALTER TABLE fellowship.membership ADD CONSTRAINT ck_membership_group_leader_has_group CHECK (role <> 'group_leader' OR group_id IS NOT NULL);
ALTER TABLE fellowship.membership ADD CONSTRAINT fk_membership_group_id_fellowship_id_group
    FOREIGN KEY (group_id, fellowship_id) REFERENCES fellowship."group" (id, fellowship_id);
CREATE INDEX ix_membership_group_id ON fellowship.membership (group_id);
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_group_and_membership_group"`
2. Review the revision. It should create `fellowship.group` (with `uq_group_id_fellowship_id` and `ix_group_fellowship_id`), add `membership.group_id` with `ix_membership_group_id`, the composite FK, the CHECK `ck_membership_group_leader_has_group`, and the new `membership` table comment. Alembic 1.19 here detects the new CHECK on an existing table (`checkconstraint_byname` plugin), so nothing needs adding by hand. The downgrade drops the CHECK, FK, index, and column before the table.
3. Apply to an isolated validation database: `uv run alembic upgrade head`.
4. Run the real-database tests. They **skip** until the schema exists, so CI does not prove the race behaviour before this migration lands:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q`
5. Smoke with End users A (Owner), B, and C (Members):
   - A: `POST /api/v1/fellowships/{id}/groups` `{"name": "Young adults", "leader_user_id": "<B>"}` → B `group_leader`, `memberCount: 1`
   - A: `POST …/groups/{groupId}/members` `{"user_id": "<C>"}` → C `groupId` set, role `member`
   - C: `GET …/members?unassigned=true` → only A
   - A: `PUT …/members/<B>/role` `{"role": "member"}` → `409 FELLOWSHIP_LAST_GROUP_LEADER`
   - A: `POST …/ownership-transfer` `{"new_owner_user_id": "<B>"}` → B `owner`, A `admin`

## Deployment order

1. Apply this migration before deploying ROO-127 code.
2. Deploy ROO-127.
3. Do not claim Group transfer, leaving a Group, archival, account-deletion handover, or role-change notifications are live (ROO-129, ROO-143, later tickets).

## For ROO-129

- Every membership change (transfer, leave, remove, archive) must call `FellowshipRepository.lock_fellowship` first, like admission and ROO-127. That lock is what keeps Group capacity, one Group per person, and the last-leader guard correct under concurrency.
- Moving a `group_leader` out of their Group must also change their role (the CHECK refuses a `group_leader` with no Group), and must pass the last-leader guard.
- Archival sets `fellowship."group".archived_at`. ROO-127 already refuses assignment to archived Groups and filters them with `status=archived`.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
