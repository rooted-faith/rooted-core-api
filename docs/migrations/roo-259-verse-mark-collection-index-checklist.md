# Human Alembic checklist — Bible mark collection index (ROO-259)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The index is declared on `BibleVerseMark` in `portal/models/bible/verse_mark.py`. Collection reads are correct without it; this index keeps a person's default list from scanning removed rows.

The table itself is [roo-258-verse-marks-checklist.md](roo-258-verse-marks-checklist.md). Apply that revision first. HTTP contract: [docs/api/bible-marks.md](../api/bible-marks.md).

## Status

**Not generated.** `alembic check` will report this index until a human revision adds it. Shared rollout stays with [ROO-263](https://linear.app/jayhsia/issue/ROO-263/generate-annotation-migrations-and-verify-the-staging-api).

## Why this index

`GET /bible/bookmarks` and `GET /bible/highlights` filter one owner and one kind, skip removed rows, and order by `created_at DESC, id DESC`.

```sql
CREATE INDEX ix_verse_marks_active_owner_kind_added
    ON bible.verse_marks (user_id, kind, created_at DESC, id DESC)
    WHERE removed_at IS NULL;
```

Scripture order joins the catalog and sorts by book sequence, chapter, and verse. Counts and the latest verse aggregate one owner's active rows. A person's collection is small, so those reads do not need a second index. Do not add color, search, tag, or folder columns.

Downgrade:

```sql
DROP INDEX bible.ix_verse_marks_active_owner_kind_added;
```

## Suggested steps

1. Autogenerate on top of the ROO-258 revision:
   ```bash
   uv run alembic revision --autogenerate -m "index_bible_verse_mark_collections"
   ```
2. Keep only this partial index. Descending `created_at` and `id`, and `WHERE removed_at IS NULL`, must survive autogenerate.
3. Apply and check:
   ```bash
   uv run alembic upgrade head
   uv run alembic downgrade -1
   uv run alembic upgrade head
   uv run alembic check
   ```
4. Confirm the collection persistence tests still pass and none are skipped:
   ```bash
   uv run pytest tests/infrastructure/persistence/repositories/bible/test_verse_mark_repository.py -q
   ```
5. Update the Status section above with the revision file name.
