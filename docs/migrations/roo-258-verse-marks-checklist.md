# Human Alembic checklist — Bible marks (`bible.verse_marks`, ROO-258)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `ae4084193aa2` (ROO-324).

## Status

**Pending.** No revision exists yet. [ROO-263](https://linear.app/jayhsia/issue/ROO-263/generate-annotation-migrations-and-verify-the-staging-api) owns generating it and applying it to staging, after ROO-259 has added its collection indexes. Until then the persistence tests in step 4 skip on an unmigrated database.

The persistence tests passed against a throwaway local database: the `rooted-core` schema at `ae4084193aa2` plus the reference DDL below. That is not evidence for the revision itself.

## Goal

Store each End user's Bookmarks and Verse highlights per verse and version, with enough of a removed mark to restore it exactly. HTTP contract: [docs/api/bible-marks.md](../api/bible-marks.md).

## Schema changes (ORM in `portal/models/bible/verse_mark.py`)

One new table in the existing `bible` schema. Nothing else changes, and there is no backfill.

```sql
CREATE TABLE bible.verse_marks (
    user_id UUID NOT NULL,
    verse_id UUID NOT NULL,
    kind VARCHAR(16) NOT NULL,
    color VARCHAR(16),
    removed_at TIMESTAMPTZ,
    receipt_id UUID,
    id UUID DEFAULT uuidv7() NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    CONSTRAINT pk_verse_marks PRIMARY KEY (id),
    CONSTRAINT uq_verse_marks_user_id_verse_id_kind UNIQUE (user_id, verse_id, kind),
    CONSTRAINT uq_verse_marks_receipt_id UNIQUE (receipt_id),
    CONSTRAINT ck_verse_marks_kind CHECK (kind IN ('bookmark', 'highlight')),
    CONSTRAINT ck_verse_marks_color CHECK (color IN ('yellow', 'green', 'blue', 'purple')),
    CONSTRAINT ck_verse_marks_highlight_color CHECK ((kind = 'highlight') = (color IS NOT NULL)),
    CONSTRAINT ck_verse_marks_removal_receipt CHECK (removed_at IS NULL OR receipt_id IS NOT NULL),
    CONSTRAINT fk_verse_marks_user_id_user FOREIGN KEY (user_id) REFERENCES app."user" (id) ON DELETE CASCADE,
    CONSTRAINT fk_verse_marks_verse_id_verses FOREIGN KEY (verse_id) REFERENCES bible.verses (id) ON DELETE RESTRICT
);
CREATE INDEX ix_verse_marks_verse_id ON bible.verse_marks (verse_id);
```

Column and table comments come from the ORM.

Notes for the review:

- **The version is part of the identity through `verse_id`.** A verse row belongs to one book of one version. `import-bible` upserts verses and keeps their ids, so re-importing a version keeps its marks.
- **One row per owner, verse, and kind, active or removed.** Removing sets `removed_at` and `receipt_id` on it; restoring clears `removed_at`; adding the mark again reuses the row. So there is at most one removed row per mark, and no cleanup job. Collection queries (ROO-259) must filter `removed_at IS NULL`.
- **`ON DELETE RESTRICT` blocks deleting a Bible version that has marks**, removed ones included. That is deliberate: a plain cascade would silently erase private data. This affects deleting version `113` in the [NIV 111 rollout](../operations/bible-niv-111-rollout.md): do that first, or decide what happens to its marks.

Downgrade drops the table, and every mark with it.

## Suggested steps

1. Autogenerate from a branch containing ROO-258 (and ROO-259, if it is ready):
   ```bash
   uv run alembic revision --autogenerate -m "add_bible_verse_marks"
   ```
2. Review the revision against the DDL above. Drop the unrelated comment change on `fellowship.invitation.name`.
3. Apply and check:
   ```bash
   uv run alembic upgrade head
   uv run alembic downgrade -1
   uv run alembic upgrade head
   uv run alembic check
   ```
4. Run the persistence tests and confirm none are skipped:
   ```bash
   uv run pytest tests/infrastructure/persistence/repositories/bible -rs
   ```
5. Update the Status section above with the revision file name.

## Deployment order

Apply this migration before deploying ROO-258 code. Without the table only the new mark routes fail (`500`); every other route works. Older code ignores the table.

## Out of scope

- Editing `alembic/versions/**` in an agent turn
- Collection, count, and latest-verse indexes (ROO-259)
