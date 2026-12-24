# Human Alembic checklist for file purpose (ROO-373)

**Pending human revision.** The database owner must create and apply the revision before deploying
the [general media filters](../api/content-files.md). Base it on the current Alembic head
(`a18b99513056` when this change was prepared). No change to `content.file_association` is needed.

## Backfill and constraints

1. Confirm Feedback writes are disabled and all existing rows are ordinary files, including deleted
   files and files without links. If private files already exist, stop rollout and identify them
   from a trusted upload inventory. Missing links cannot establish a general purpose.
2. Generate and review the revision against `portal/models/content/file.py`. Keep the server
   default so old writers and omitted values still produce general files. The constant default
   backfills existing rows as part of the column addition. Source `1` means `FileUploadSource.APP`.
   The privacy check also rejects a null source for Feedback.

```sql
ALTER TABLE content.file ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'general',
    ADD CONSTRAINT ck_file_purpose CHECK (purpose IN ('general', 'feedback')),
    ADD CONSTRAINT ck_file_feedback_private CHECK (purpose <> 'feedback' OR (source IS NOT DISTINCT FROM 1 AND NOT is_public));
```

3. On a disposable database, verify upgrade, downgrade and re-upgrade with ordinary files already
   present. Check that existing counts match, that omitted purpose defaults to `general`, and that
   unknown purposes, public Feedback and non-App Feedback are rejected.
4. Run `uv run pytest tests/routers/admin/v1/content/test_file.py -rs` on the upgraded schema.
   Require all tests to run without migration or database skips.

## Rollout and rollback

Apply the revision first in each environment. Keep Feedback uploads disabled until **all** general
media readers and writers run the purpose-aware version, including any old instances draining traffic.
Confirm private storage provisioning (ROO-372) before enabling submission (ROO-374).
Feedback attachments use separate objects, even for identical bytes, and only the authorized detail
flow (ROO-376) may sign them.

Before the first Feedback write, downgrade can drop both checks and the column after rolling back the API.
Once private objects exist, disable submission and keep the purpose-aware readers and column in place.
An old reader or a dropped purpose column would expose retained private files. Roll forward with a fix.
