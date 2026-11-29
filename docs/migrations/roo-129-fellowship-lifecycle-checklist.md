# Human Alembic checklist — Fellowship departure, removal, transfer, archive, and dissolution (ROO-129)

Agents must **not** add, modify, or delete files under `alembic/versions/`.

## Status

**No migration is needed.** ROO-129 changes no ORM model. It writes only columns that ROO-123, ROO-125, and ROO-127 already created:

| Behaviour | Table and columns written |
| --- | --- |
| Leave, remove | `fellowship.membership`: `is_deleted = true`, `delete_reason = 'left' \| 'removed'` |
| Remove | `fellowship.reentry_restriction`: new row (`fellowship_id`, `user_id`, `restricted_by_user_id`) |
| Lift restriction | `fellowship.reentry_restriction`: `lifted_at`, `lifted_by_user_id` |
| Transfer | `fellowship.membership`: `group_id`, `role` (`group_leader` → `member`) |
| Archive | `fellowship."group"`: `archived_at`; `fellowship.membership`: `group_id = NULL`, `role` (`group_leader` → `member`) |
| Dissolve | `fellowship.fellowship` and its active `fellowship.membership` rows: `is_deleted = true`, `delete_reason = 'dissolved'`; pending `fellowship.application` rows: `status = 'cancelled'`, `decided_at` |
| Leave, remove, dissolve | `app.user_preferences`: `primary_fellowship_id = NULL` where it named this Fellowship |

Existing constraints already hold the new states:

- `uq_membership_active_user` covers only `is_deleted = false`, so a rejoin inserts a new membership row next to the ended one.
- `uq_membership_one_owner` ignores ended rows.
- `uq_reentry_restriction_active` allows one unlifted restriction per person per Fellowship.
- `ck_membership_group_leader_has_group` is why transfer to no Group and archive turn a `group_leader` into a `member`.
- Ended membership rows keep their last `role` and `group_id` as history. The composite Group FK still holds, because Groups are never deleted.

`delete_reason` is `String(64)` with no CHECK, so no constraint change is needed for the new values.

## Verification done by the agent

On the local database at the ROO-127 head (`d6e9461be9e8`), `tests/infrastructure/persistence/repositories/fellowship/test_fellowship_lifecycle_concurrency.py` passed against real PostgreSQL: leave and rejoin, removal/restriction/lift/rejoin, concurrent departure of two Group Leaders, concurrent transfers into the last Group place, archive racing an assignment, and dissolution cleanup.

## Smoke steps (End users A Owner, B Group Leader, C and D Members)

1. A: `POST /api/v1/fellowships/{id}/groups` `{"name": "Old", "leader_user_id": "<B>"}`, assign C. Create `New` led by A.
2. A: `PUT …/members/<C>/group` `{"group_id": "<New>"}` → C in New, `role: member`.
3. B: `POST …/leave` → `409 FELLOWSHIP_LAST_GROUP_LEADER`.
4. A: `POST …/groups/<Old>/archive` → `status: archived`, no members. B is now an Unassigned `member`.
5. B: `POST …/leave` → `204`. B rejoins through an invitation → Unassigned `member`.
6. A: `DELETE …/members/<D>` → `204`. D joining through an invitation → `409 FELLOWSHIP_REENTRY_RESTRICTED`.
7. A: `DELETE …/reentry-restrictions/<D>` → `204`. D can join again.
8. A: `POST …/dissolution` → `204`. Everyone's `GET /api/v1/fellowships` no longer lists it.

## Deployment order

1. The ROO-127 migration (`d6e9461be9e8`) must already be applied.
2. Deploy ROO-129. No schema step.
3. Do not claim account-deletion handover (ROO-148), lifecycle notifications (ROO-143), or content archive behaviour (ROO-131) are live.
