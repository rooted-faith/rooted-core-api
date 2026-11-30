# Human Alembic checklist — Fellowship notification preferences (ROO-143)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision.

## Status

**Revision not generated yet.** Current head is `59fa033ffd5c` (ROO-139).

The agent checked the delta on a throwaway database: `alembic upgrade head`, then the DDL below. All 108 tests in `tests/infrastructure/persistence/repositories/fellowship` passed there, including the 3 new preference tests. `alembic check` then showed only comment differences for the new table, because the reference DDL has no comments. The throwaway database was dropped afterwards.

## Goal

Store each member's push switches for one Fellowship. HTTP contract: [docs/api/fellowship-notifications.md](../api/fellowship-notifications.md).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

The table uses the audit + soft-delete mixins (`id uuidv7()`, `created_*`, `updated_*`, `delete_reason`, `is_deleted`). It keys on `membership_id`, not `user_id`. An ended membership takes its preferences out of every view, and a rejoin (a new membership row) starts from the defaults.

1. **New table** `fellowship.notification_preference`
   - `membership_id` UUID NOT NULL FK → `fellowship.membership.id` ON DELETE CASCADE, indexed (`ix_notification_preference_membership_id`)
   - `paused` BOOLEAN NOT NULL default `false`
   - One BOOLEAN NOT NULL default `true` per category: `announcements`, `schedule_changes`, `comments`, `prayers`, `group_and_role_changes`, `applications`, `awaiting_group_leader`, `care_requests`
   - Partial unique index `uq_notification_preference_membership` on `(membership_id)` WHERE `is_deleted = false`. The repository upserts against it (`ON CONFLICT (membership_id) WHERE is_deleted = false`), so its predicate must match exactly.

No existing table changes, no data backfill, and no new system settings. A member with no row gets the defaults.

Reference DDL (what was applied to the validation database):

```sql
CREATE TABLE fellowship.notification_preference (
    membership_id UUID NOT NULL,
    paused BOOLEAN DEFAULT false NOT NULL,
    announcements BOOLEAN DEFAULT true NOT NULL,
    schedule_changes BOOLEAN DEFAULT true NOT NULL,
    comments BOOLEAN DEFAULT true NOT NULL,
    prayers BOOLEAN DEFAULT true NOT NULL,
    group_and_role_changes BOOLEAN DEFAULT true NOT NULL,
    applications BOOLEAN DEFAULT true NOT NULL,
    awaiting_group_leader BOOLEAN DEFAULT true NOT NULL,
    care_requests BOOLEAN DEFAULT true NOT NULL,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    delete_reason VARCHAR(64),
    is_deleted BOOLEAN DEFAULT false NOT NULL,
    CONSTRAINT pk_notification_preference PRIMARY KEY (id),
    CONSTRAINT fk_notification_preference_membership_id_membership FOREIGN KEY (membership_id) REFERENCES fellowship.membership (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX uq_notification_preference_membership ON fellowship.notification_preference (membership_id) WHERE is_deleted = false;
CREATE INDEX ix_notification_preference_membership_id ON fellowship.notification_preference (membership_id);
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_notification_preference"`
2. Review the revision. It should create the table with its FK, both indexes (the unique one with its `postgresql_where`), the boolean server defaults, and the table/column comments. The downgrade drops the table.
3. Apply to an isolated validation database: `uv run alembic upgrade head`, then `downgrade -1` and `upgrade head` again.
4. Run the real-database tests. They **skip** until the table exists:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q`
5. Optional smoke with End users A (Owner) and C (Member), both in Fellowships F1 and F2:
   - C: `GET /api/v1/fellowships/<F1>/notification-preferences` → 5 categories, all `true`, `paused: false`
   - C: `PATCH …/<F1>/notification-preferences` `{"paused": true, "categories": {"comments": false}}` → `paused: true`, `comments: false`
   - C: `GET …/<F2>/notification-preferences` → still all defaults
   - C: `PATCH …/<F1>/notification-preferences` `{"categories": {"applications": false}}` → `403 FELLOWSHIP_PERMISSION_DENIED`
   - A: `GET …/<F1>/notification-preferences` → 8 categories

## Deployment order

1. Apply this migration before deploying ROO-143 code.
2. Deploy ROO-143.
3. Do not claim Fellowship pushes are live. Sending them is a later integration ticket.

## For later tickets

- **Delivery (integration ticket):** use `push_allowed` and `notification_data` from `portal/domain/fellowship/notifications.py`. Read the recipient's current membership and preferences after the change commits. A gateway failure must not fail or repeat the change.
- **ROO-148 (account deletion):** rows cascade when their membership row is hard-deleted. If deletion only soft-deletes memberships, it must also delete that person's `notification_preference` rows, including rows under memberships that ended earlier. Deletion that leaves a Group without a leader sends `group.awaiting_leader` to Owners/Admins.
- **ROO-144 (client):** build the settings screen from the `categories` list the server returns; do not hard-code which roles see which switch.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Push delivery, an inbox, read/unread state, OS permission, and the daily devotional reminder
