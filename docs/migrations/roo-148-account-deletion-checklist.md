# Human rollout checklist — End-user account deletion (ROO-148)

Agents must **not** add, modify, or delete files under `alembic/versions/`.

## Status

**No schema change and no revision.** ROO-148 adds no table, column, index, or constraint. It relies on the delete rules that earlier Fellowship revisions already created. HTTP contract: [docs/api/account-deletion.md](../api/account-deletion.md).

## What the deletion depends on

The service deletes Posts, Shares, and Prayer requests explicitly. Then it deletes `app.user`, and, unless the credential is also an Admin User, `auth.user`. Everything else follows from these foreign keys. If one of them is missing or different in an environment, deletion either fails or keeps data it should remove. Check before enabling the route there:

| Referencing column | References | `ON DELETE` | Effect |
| --- | --- | --- | --- |
| `app.user.auth_user_id` | `auth.user` | CASCADE | Credential deletion takes the End user |
| `auth.identity_link`, `auth.refresh_token`, `auth.device`, `auth.user_profile`, `auth.user_role` `.user_id` | `auth.user` | CASCADE | Provider links and sessions go |
| `fellowship.report.reviewed_by_admin_user_id` | `auth.user` | SET NULL | Reviews stay |
| `app.user_preferences`, `devotion.encounter_days`, `devotion.encounter_streaks`, `devotion.lesson_notes` `.user_id` | `app.user` | CASCADE | Private data goes |
| `push.device.end_user_id`, `push.notification.end_user_id` | `app.user` | CASCADE | Devices and Notifications go |
| `fellowship.membership.user_id`, `fellowship.application.user_id`, `fellowship.reentry_restriction.user_id` | `app.user` | CASCADE | Participation goes |
| `fellowship.publication_comment.author_user_id`, `fellowship.publication_prayer.user_id`, `fellowship.gathering_rsvp.user_id` | `app.user` | CASCADE | Responses go |
| `fellowship.care_request`, `fellowship.care_tracking`, `fellowship.notification_preference`, `fellowship.gathering_rsvp` `.membership_id` | `fellowship.membership` | CASCADE | Go with the membership |
| `fellowship.publication.author_user_id` / `author_membership_id` | `app.user` / `fellowship.membership` | SET NULL | Announcements/Gatherings stay, authorless |
| `fellowship.publication.pinned_by_user_id`, `status_changed_by_user_id`; `fellowship.invitation.created_by_user_id`, `revoked_by_user_id`; `fellowship.application.decided_by_user_id`; `fellowship.reentry_restriction.restricted_by_user_id`, `lifted_by_user_id`; `fellowship.care_request.acknowledged_by_user_id`; `fellowship.care_tracking.identified_by_user_id`, `status_updated_by_user_id`; `fellowship.report.reporter_user_id`, `reporter_membership_id`; `fellowship.publication_comment.author_membership_id` | `app.user` / `fellowship.membership` | SET NULL | Other people's records stay |
| Comments, prayers, RSVPs, reports, audience groups, gathering arrangement/rules/exceptions | `fellowship.publication` | CASCADE | Go with a deleted Post/Share/Prayer request |

Verification query (compare with the table; every row must match):

```sql
SELECT c.conrelid::regclass AS referencing, c.confrelid::regclass AS referenced, c.confdeltype AS on_delete, pg_get_constraintdef(c.oid)
FROM pg_constraint c
WHERE c.contype = 'f'
  AND c.confrelid IN ('auth."user"'::regclass, 'app."user"'::regclass, 'fellowship.membership'::regclass, 'fellowship.publication'::regclass)
ORDER BY 2, 1;
-- confdeltype: c = CASCADE, n = SET NULL
```

Validated on the local database at `67d8cf189e7f` (head): every rule above matched. `tests/infrastructure/persistence/repositories/app/test_account_deletion.py` passed against it.

## Prerequisite revisions

The environment must be at or beyond the ROO-145 revision `67d8cf189e7f`. Deletion touches `fellowship.report`, and the real-PostgreSQL tests skip without it.

## Operations notes

- Deletion is permanent. There is no restore. Database backups still hold deleted rows until they rotate out of retention. Document this in the privacy copy (ROO-152).
