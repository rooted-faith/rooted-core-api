# Human Alembic checklist for App feedback (`app.feedback`, ROO-374)

Agents must **not** add, modify, or delete files under `alembic/versions/`.

## Status

**Revision created:** `2026_12_24_1426-86c9b9883f92.py`, on top of `e2138bfa40b7` (ROO-373).

## Schema change (ORM in `portal/models/app/feedback.py`)

One new table in the existing `app` schema. Nothing else changes, and there is no backfill.

```sql
CREATE TABLE app.feedback (
    category VARCHAR(16) NOT NULL,
    content TEXT NOT NULL,
    email VARCHAR(320),
    user_id UUID,
    user_name VARCHAR(100),
    app_version VARCHAR(32) NOT NULL,
    build_number VARCHAR(32) NOT NULL,
    platform VARCHAR(16) NOT NULL,
    os_version VARCHAR(64) NOT NULL,
    device_model VARCHAR(128) NOT NULL,
    locale VARCHAR(35) NOT NULL,
    status VARCHAR(16) DEFAULT 'new' NOT NULL,
    internal_note TEXT,
    updated_by UUID,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    CONSTRAINT pk_feedback PRIMARY KEY (id),
    CONSTRAINT ck_feedback_category CHECK (category IN ('problem', 'suggestion', 'content_error', 'other')),
    CONSTRAINT ck_feedback_status CHECK (status IN ('new', 'in_progress', 'resolved', 'closed')),
    CONSTRAINT ck_feedback_platform CHECK (platform IN ('ios', 'android'))
);
```

Column and table comments come from the ORM.

- **No foreign keys, on purpose.** `user_id` (`app.user.id`) and `updated_by` (`auth.user.id`) are snapshots. Deleting an account must not change or remove its feedback.
- **Kept indefinitely.** Do not add a cleanup job or an R2 expiry rule.
- Images use the existing `content.file` and `content.file_association` tables (`resource_name = 'feedback'`, `resource_id` = the feedback ID, `sequence` from 0).

## Steps

1. `uv run alembic revision --autogenerate -m "add_app_feedback"`
2. Review it against the DDL above. Drop the unrelated comment change on `fellowship.invitation.name`.
3. Run `upgrade head`, `downgrade -1`, and `upgrade head` on a disposable database.
4. Run `uv run pytest tests/routers/apis/v1/test_feedback.py -rs`. Require all tests to run without skips.
5. Update the Status section with the revision file name.

## Rollout

1. Apply this migration and ROO-373's before deploying the code. Without the table every submission fails with `500`.
2. Confirm that every running instance has the ROO-373 general media filters. An older instance could expose private images.
3. Confirm the private bucket and credentials for the environment ([cloudflare-r2.md](../operations/cloudflare-r2.md), ROO-372). Until then submissions with images answer `503`. Text-only submissions work.
4. Confirm that `TRUSTED_CLIENT_IP_HEADER` matches the environment's proxy. If it is unset behind a proxy, all guests share the proxy's address and its five submissions a day.
5. Confirm that the proxy limits request bodies. About 8 MB fits three images. The API checks image sizes only after it has received the whole request.
6. Submit one test with an image. Check the row, the ordered association, and that anonymous access to the object fails.

## Objects left in storage

A failed upload or database write deletes the objects it created. Two cases can still leave one behind, always private and without a file row:

- The cleanup delete itself fails. The log has `Feedback upload cleanup left objects in storage` with the keys.
- The final commit fails. The API cannot tell whether the commit reached the database, so it keeps the objects rather than risk removing images of a stored submission.

## Rollback

Before the first submission, roll back the code and downgrade. Afterwards a downgrade destroys the feedback, so roll back only the code and keep the table.
