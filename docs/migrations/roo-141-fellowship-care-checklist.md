# Human Alembic checklist — Fellowship Member care (ROO-141)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision.

## Status

**Revision generated:** `alembic/versions/2026_11_29_1602-14a08beef2c8.py` (revises `1578514860db`). On the development database it upgraded, downgraded, and upgraded again cleanly. `alembic check` then reported no new upgrade operations. `uv run pytest tests/infrastructure/persistence/repositories/fellowship` passed (73 passed, none skipped), the 5 care tests included. The manual smoke below was skipped: the HTTP-seam and real-PostgreSQL tests cover the same rules.

Before the revision, the agent checked the delta on a throwaway database: `alembic upgrade head` (at `1578514860db`, after ROO-131), then the DDL below. Alembic `compare_metadata` against the ORM then showed only comment differences for the two new tables, because the reference DDL has no comments. The full suite passed on that database (944 passed).

## Goal

Store a member's own care request apart from the managers' tracking, so neither can overwrite the other. HTTP contract: [docs/api/fellowship-care.md](../api/fellowship-care.md).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

Both tables use the audit + soft-delete mixins (`id uuidv7()`, `created_*`, `updated_*`, `delete_reason`, `is_deleted`). Both key on `membership_id`, not `user_id`. An ended membership takes its care out of every view, and a rejoin (a new membership row) starts with none.

1. **New table** `fellowship.care_request`
   - `membership_id` UUID NOT NULL FK → `fellowship.membership.id` ON DELETE CASCADE, indexed (`ix_care_request_membership_id`)
   - `status` `String(16)` NOT NULL default `'open'`; CHECK `ck_care_request_status`: `open | cancelled`
   - `cancelled_at` timestamptz NULL; CHECK `ck_care_request_cancelled_at_matches_status`: `(status = 'cancelled') = (cancelled_at IS NOT NULL)`
   - `acknowledged_at` timestamptz NULL, `acknowledged_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL
   - Partial unique index `uq_care_request_open_membership` on `(membership_id)` WHERE `status = 'open' AND is_deleted = false`: at most one open request per membership
   - `created_at` is the request time
2. **New table** `fellowship.care_tracking`
   - `membership_id` UUID NOT NULL FK → `fellowship.membership.id` ON DELETE CASCADE, indexed (`ix_care_tracking_membership_id`)
   - `status` `String(16)` NOT NULL; CHECK `ck_care_tracking_status`: `pending | following_up | completed`
   - `identified_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL (the first tracking write); `created_at` is when
   - `status_updated_at` timestamptz NOT NULL, `status_updated_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL
   - Partial unique index `uq_care_tracking_membership` on `(membership_id)` WHERE `is_deleted = false`: one tracking row per membership

Neither table has a free-text column. No existing table changes, no data backfill, and no new system settings.

Reference DDL (what was applied to the validation database):

```sql
CREATE TABLE fellowship.care_request (
    membership_id UUID NOT NULL,
    status VARCHAR(16) DEFAULT 'open' NOT NULL,
    cancelled_at TIMESTAMP WITH TIME ZONE,
    acknowledged_at TIMESTAMP WITH TIME ZONE,
    acknowledged_by_user_id UUID,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    delete_reason VARCHAR(64),
    is_deleted BOOLEAN DEFAULT false NOT NULL,
    CONSTRAINT pk_care_request PRIMARY KEY (id),
    CONSTRAINT ck_care_request_status CHECK (status IN ('open', 'cancelled')),
    CONSTRAINT ck_care_request_cancelled_at_matches_status CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL)),
    CONSTRAINT fk_care_request_membership_id_membership FOREIGN KEY (membership_id) REFERENCES fellowship.membership (id) ON DELETE CASCADE,
    CONSTRAINT fk_care_request_acknowledged_by_user_id_user FOREIGN KEY (acknowledged_by_user_id) REFERENCES app."user" (id) ON DELETE SET NULL
);
CREATE INDEX ix_care_request_membership_id ON fellowship.care_request (membership_id);
CREATE UNIQUE INDEX uq_care_request_open_membership ON fellowship.care_request (membership_id) WHERE status = 'open' AND is_deleted = false;

CREATE TABLE fellowship.care_tracking (
    membership_id UUID NOT NULL,
    status VARCHAR(16) NOT NULL,
    identified_by_user_id UUID,
    status_updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    status_updated_by_user_id UUID,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    delete_reason VARCHAR(64),
    is_deleted BOOLEAN DEFAULT false NOT NULL,
    CONSTRAINT pk_care_tracking PRIMARY KEY (id),
    CONSTRAINT ck_care_tracking_status CHECK (status IN ('pending', 'following_up', 'completed')),
    CONSTRAINT fk_care_tracking_membership_id_membership FOREIGN KEY (membership_id) REFERENCES fellowship.membership (id) ON DELETE CASCADE,
    CONSTRAINT fk_care_tracking_identified_by_user_id_user FOREIGN KEY (identified_by_user_id) REFERENCES app."user" (id) ON DELETE SET NULL,
    CONSTRAINT fk_care_tracking_status_updated_by_user_id_user FOREIGN KEY (status_updated_by_user_id) REFERENCES app."user" (id) ON DELETE SET NULL
);
CREATE INDEX ix_care_tracking_membership_id ON fellowship.care_tracking (membership_id);
CREATE UNIQUE INDEX uq_care_tracking_membership ON fellowship.care_tracking (membership_id) WHERE is_deleted = false;
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_care_request_and_tracking"`
2. Review the revision. It should create both tables with their CHECKs, FKs, the two `ix_*_membership_id` indexes, the two partial unique indexes (with their `postgresql_where`), and the table/column comments. The downgrade drops both tables.
3. Apply to an isolated validation database: `uv run alembic upgrade head`, then `downgrade -1` and `upgrade head` again.
4. Run the real-database tests. They **skip** until the tables exist:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q`
5. Smoke with End users A (Owner), B (Group Leader of Group G), C (Member of G), and D (Member of another Group):
   - C: `POST /api/v1/fellowships/{id}/care/request` → `status: "open"`; again → same `id`
   - B: `GET …/care/members` → only C; `POST …/care/members/<C>/acknowledgement` → `acknowledgedByUserId: B`, request still `open`
   - B: `PUT …/care/members/<C>/tracking` `{"status": "completed"}` → C's request still `open`
   - C: `GET …/care/request` → request only, no tracking
   - B: `GET …/care/members/<D>` → `403 FELLOWSHIP_PERMISSION_DENIED`; D: `GET …/care/members` → `403`
   - A: transfer C to another Group → B: `GET …/care/members/<C>` → `403`

## Deployment order

1. Apply this migration before deploying ROO-141 code.
2. Deploy ROO-141.
3. Do not claim care notifications are live. Routing to Group Leaders (falling back to Owners/Admins) with generic push text belongs to the notification ticket.

## For later tickets

- **ROO-148 (account deletion):** care rows cascade when their membership row is hard-deleted. If deletion only soft-deletes memberships, it must also delete that person's `care_request` and `care_tracking` rows, including rows under memberships that ended earlier. Leaving or removal keeps those rows under the ended membership, where no route can read them. Actor columns are `SET NULL`, so deleting a manager's account keeps other people's records.
- **Retention after ordinary departure** is not decided. If product wants care rows erased when someone leaves, add that to the departure service in a follow-up ticket.
- **ROO-142 (client):** use the routes in [fellowship-care.md](../api/fellowship-care.md). Show care management only to roles the server authorizes. The server re-checks on every call.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Free-text notes, care history beyond the current state, and activity-based care inference
