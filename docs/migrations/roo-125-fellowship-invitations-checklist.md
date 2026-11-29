# Human Alembic checklist — Fellowship invitations, applications, reentry restrictions (ROO-125)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision.

## Status

**Pending human migration.** Application code lands with ROO-125. The admission routes fail until these tables exist. The real-PostgreSQL tests in `tests/infrastructure/persistence/repositories/fellowship/` skip until then.

## Goal

Persist reusable Fellowship invitations (one token for both link and QR code), approval applications, and removal-based reentry restrictions. HTTP contract: [docs/api/fellowship-admission.md](../api/fellowship-admission.md).

## Schema changes (ORM in `portal/models/fellowship/fellowship.py`)

The `fellowship` schema and `ALLOWED_SCHEMAS` entry already exist (ROO-123). All three tables use the audit + soft-delete mixins (`id uuidv7()`, `created_*`, `updated_*`, `delete_reason`, `is_deleted`).

1. **Table** `fellowship.invitation`
   - `fellowship_id` UUID NOT NULL FK → `fellowship.fellowship.id` ON DELETE CASCADE, indexed
   - `token` `String(64)` NOT NULL, **UNIQUE** (`uq_invitation_token`)
   - `admission_policy` `String(16)` NOT NULL, CHECK `direct|approval`
   - `validity` `String(16)` NOT NULL, CHECK `7d|30d|permanent`
   - `expires_at` timestamptz NULL; CHECK `(validity = 'permanent') = (expires_at IS NULL)` (`ck_invitation_expires_at_matches_validity`)
   - `revoked_at` timestamptz NULL
   - `created_by_user_id`, `revoked_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL
2. **Table** `fellowship.application`
   - `fellowship_id` UUID NOT NULL FK → `fellowship.fellowship.id` ON DELETE CASCADE, indexed
   - `invitation_id` UUID NULL FK → `fellowship.invitation.id` ON DELETE SET NULL
   - `user_id` UUID NOT NULL FK → `app.user.id` ON DELETE CASCADE, indexed
   - `status` `String(16)` NOT NULL, server default `'pending'`, CHECK `pending|approved|rejected|cancelled`
   - `covenant_accepted_at` timestamptz NOT NULL
   - `decided_at` timestamptz NULL
   - `decided_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL
   - Partial unique index `uq_application_pending_user`:
     `UNIQUE (fellowship_id, user_id) WHERE status = 'pending' AND is_deleted = false`
3. **Table** `fellowship.reentry_restriction`
   - `fellowship_id` UUID NOT NULL FK → `fellowship.fellowship.id` ON DELETE CASCADE, indexed
   - `user_id` UUID NOT NULL FK → `app.user.id` ON DELETE CASCADE, indexed
   - `restricted_by_user_id`, `lifted_by_user_id` UUID NULL FK → `app.user.id` ON DELETE SET NULL
   - `lifted_at` timestamptz NULL
   - Partial unique index `uq_reentry_restriction_active`:
     `UNIQUE (fellowship_id, user_id) WHERE lifted_at IS NULL AND is_deleted = false`
   - ROO-125 only reads this table. ROO-129 writes it on removal and lift.
   - **For ROO-129:** removal (membership end + restriction insert) and lift must call `FellowshipRepository.lock_fellowship` first, like every admission mutation. Otherwise a removal can interleave with a concurrent join or approval and the restriction check can be bypassed.

No new system settings: capacity still reads `fellowship.max_active_members` (seeded by ROO-123).

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_invitation_application_reentry_restriction"`
2. Review the revision. It should only create the three tables, their FKs, CHECKs, the unique token constraint, the two partial unique indexes (with `postgresql_where`), and the `ix_*` indexes. Autogenerate may miss `postgresql_where` on partial indexes in some versions — confirm both.
3. Apply to an isolated validation database: `uv run alembic upgrade head`.
4. Run the real-database tests. They **skip** until the tables exist, so CI does not prove the race behaviour before this migration lands:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q`
5. Smoke with two End users A (Owner) and B:
   - A: `POST /api/v1/fellowships/{id}/invitations` `{"admission_policy": "approval"}` → `expiresAt` 7 days out
   - B: `GET /api/v1/fellowship-invitations/{token}` → `viewerState: "can_join"`
   - B: `POST /api/v1/fellowship-invitations/{token}/join` `{"covenant_accepted": true}` → `pending_approval`
   - A: `GET /api/v1/fellowships/{id}/applications` → B listed; `POST …/approve` → `approved`
   - A: `POST …/invitations/{invitationId}/revoke`; B: resolve → `410 FELLOWSHIP_INVITATION_REVOKED`

## Deployment order

1. Apply this migration before deploying ROO-125 code.
2. Deploy ROO-125.
3. Do not claim removal, lifting restrictions, Group assignment, or admission notifications are live (ROO-127, ROO-129, later tickets).

## Also in this branch (no schema change)

`FellowshipRepository.admit_member_atomically` (ROO-123) took its `FOR UPDATE` lock through a fetch helper, which runs outside a transaction, so the lock was released at once and concurrent admissions could overfill a Fellowship. It now locks through `lock_fellowship`, which opens the request transaction first. The real-PostgreSQL race tests cover this.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
