# Human Alembic checklist — Prayer requests, prayer, and comments (ROO-133)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `14a08beef2c8` (ROO-141).

## Status

**Revision generated:** `alembic/versions/2026_11_29_1654-306380eca910.py` (revises `14a08beef2c8`). Autogenerate reported the changed `ck_publication_kind` through the `env.py` hook and emitted its drop + re-create in both directions. On the local database it upgraded, downgraded, and upgraded again cleanly. `alembic check` reported no new upgrade operations, `ck_publication_kind` lists `'prayer'`, and all 81 real-PostgreSQL Fellowship tests passed with none skipped. The publication routes fail on any database without this revision, and `tests/infrastructure/persistence/repositories/fellowship/test_fellowship_prayer_comment_repository.py` skips there.

## Changed CHECK: `ck_publication_kind`

`ck_publication_kind` already exists. Its text changes from `kind IN ('post', 'share', 'announcement')` to `kind IN ('post', 'share', 'announcement', 'prayer')`.

Alembic's default never compares the body of an existing CHECK: same name means "unchanged", and `alembic check` passed while this one was stale. **This branch fixes that in `alembic/env.py`** (`RootedPostgresqlImpl.compare_check_constraint`). It compares the quoted values on both sides (`portal/libs/database/check_constraint_literals.py`), because PostgreSQL stores the text rewritten. Autogenerate now logs

```
Detected changed check constraint 'ck_publication_kind' on table 'publication': allowed values added: 'prayer'
```

and emits a drop + add in `upgrade()` and the reverse in `downgrade()`. No hand edit is needed. It sees changed value lists only; a changed operator or column inside a CHECK still needs a hand edit.

**If you generated the revision before this hook** (`2026_11_29_1635-f89dd9d0982b.py` without `ck_publication_kind`): `uv run alembic downgrade -1`, delete that file, and run step 1 again.

## Goal

Persist Prayer requests as a publication kind with an author-set outcome, one prayer acknowledgement per End user and request, and comments (Encouragements on Prayer requests) on any publication. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

1. **`fellowship.publication`** (existing):
   - `ck_publication_kind` gains `'prayer'` (detected by the `env.py` hook, above).
   - New nullable columns: `prayer_outcome VARCHAR(16)`, `answered_at TIMESTAMPTZ`, `answer_note TEXT`. Existing rows stay valid: they are not Prayer requests, so all three stay `NULL`.
   - New CHECKs (autogenerate emits these):
     - `ck_publication_prayer_outcome_prayer_only`: Prayer requests always have an outcome, other kinds never.
     - `ck_publication_prayer_outcome`: `ongoing | answered`.
     - `ck_publication_answered_at_matches_outcome`: `answered_at` is set exactly when answered.
     - `ck_publication_answer_note_answered_only`.
   - Comment changes on `kind` and on the table.
2. **New table `fellowship.publication_comment`** (audit mixin; withdrawal is a status, not a soft delete):
   - Composite FK `(publication_id, fellowship_id)` → `fellowship.publication (id, fellowship_id)` ON DELETE CASCADE: **the database refuses a comment filed under another Fellowship.** Uses the existing `uq_publication_id_fellowship_id`.
   - `author_user_id` FK → `app.user` ON DELETE **CASCADE**, NOT NULL: account deletion deletes the person's comments (ROO-148).
   - `author_membership_id` FK → `fellowship.membership` ON DELETE SET NULL: withdrawal rights follow the membership.
   - `status` CHECK `active | withdrawn`; `withdrawn_at` CHECK matches status.
   - Indexes `ix_publication_comment_publication_id_created_at` (thread order) and `ix_publication_comment_author_user_id`.
3. **New table `fellowship.publication_prayer`** (audit mixin; rows are never edited or removed by the App):
   - `publication_id` FK → `fellowship.publication` ON DELETE CASCADE.
   - `user_id` FK → `app.user` ON DELETE **CASCADE**: account deletion removes the person's prayer participation.
   - **Unique `uq_publication_prayer_publication_id_user_id`**: this is the persisted per-person uniqueness. The repository inserts with `ON CONFLICT DO NOTHING` on it.
   - Index on `user_id`.

No new system settings. No data backfill.

Reference DDL (what was applied to the validation database):

```sql
ALTER TABLE fellowship.publication ADD COLUMN prayer_outcome VARCHAR(16);
COMMENT ON COLUMN fellowship.publication.prayer_outcome IS 'Prayer requests only: ongoing|answered; withdrawal is status, never an outcome';
ALTER TABLE fellowship.publication ADD COLUMN answered_at TIMESTAMP WITH TIME ZONE;
COMMENT ON COLUMN fellowship.publication.answered_at IS 'When the author marked the Prayer request answered';
ALTER TABLE fellowship.publication ADD COLUMN answer_note TEXT;
COMMENT ON COLUMN fellowship.publication.answer_note IS 'Optional author note on how the prayer was answered';
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_kind;
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_kind CHECK (kind IN ('post', 'share', 'announcement', 'prayer'));
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_prayer_outcome_prayer_only CHECK ((kind = 'prayer') = (prayer_outcome IS NOT NULL));
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_prayer_outcome CHECK (prayer_outcome IS NULL OR prayer_outcome IN ('ongoing', 'answered'));
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_answered_at_matches_outcome CHECK ((prayer_outcome IS NOT DISTINCT FROM 'answered') = (answered_at IS NOT NULL));
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_answer_note_answered_only CHECK (answer_note IS NULL OR prayer_outcome = 'answered');
COMMENT ON COLUMN fellowship.publication.kind IS 'post|share|announcement|prayer';
COMMENT ON TABLE fellowship.publication IS 'Fellowship Post, Share, Announcement, or Prayer request; audience is fixed at publication (ADR 0017)';
CREATE TABLE fellowship.publication_comment (
	publication_id UUID NOT NULL, 
	fellowship_id UUID NOT NULL, 
	author_user_id UUID NOT NULL, 
	author_membership_id UUID, 
	body TEXT NOT NULL, 
	status VARCHAR(16) DEFAULT 'active' NOT NULL, 
	withdrawn_at TIMESTAMP WITH TIME ZONE, 
	id UUID DEFAULT uuidv7() NOT NULL, 
	created_by_id UUID, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	updated_by_id UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	CONSTRAINT pk_publication_comment PRIMARY KEY (id), 
	CONSTRAINT fk_publication_comment_publication_id_fellowship_id_publication FOREIGN KEY(publication_id, fellowship_id) REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE, 
	CONSTRAINT ck_publication_comment_status CHECK (status IN ('active', 'withdrawn')), 
	CONSTRAINT ck_publication_comment_withdrawn_at_matches_status CHECK ((status = 'withdrawn') = (withdrawn_at IS NOT NULL)), 
	CONSTRAINT fk_publication_comment_author_user_id_user FOREIGN KEY(author_user_id) REFERENCES app."user" (id) ON DELETE CASCADE, 
	CONSTRAINT fk_publication_comment_author_membership_id_membership FOREIGN KEY(author_membership_id) REFERENCES fellowship.membership (id) ON DELETE SET NULL
);
CREATE INDEX ix_publication_comment_publication_id_created_at ON fellowship.publication_comment (publication_id, created_at);
CREATE INDEX ix_publication_comment_author_user_id ON fellowship.publication_comment (author_user_id);
COMMENT ON COLUMN fellowship.publication_comment.publication_id IS 'FK to fellowship.publication (same Fellowship)';
COMMENT ON COLUMN fellowship.publication_comment.fellowship_id IS 'Fellowship of the publication';
COMMENT ON COLUMN fellowship.publication_comment.author_user_id IS 'Comment author (app.user.id); account deletion deletes the comment';
COMMENT ON COLUMN fellowship.publication_comment.author_membership_id IS 'Membership the author wrote under; withdrawal rights end with it';
COMMENT ON COLUMN fellowship.publication_comment.body IS 'Comment text; never rewritten by moderators';
COMMENT ON COLUMN fellowship.publication_comment.status IS 'active|withdrawn';
COMMENT ON COLUMN fellowship.publication_comment.withdrawn_at IS 'When the author withdrew it';
COMMENT ON COLUMN fellowship.publication_comment.id IS 'Primary Key';
COMMENT ON COLUMN fellowship.publication_comment.created_by_id IS 'Create User ID';
COMMENT ON COLUMN fellowship.publication_comment.created_at IS 'Create Date';
COMMENT ON COLUMN fellowship.publication_comment.created_by IS 'Create User Name';
COMMENT ON COLUMN fellowship.publication_comment.updated_by_id IS 'Update User ID';
COMMENT ON COLUMN fellowship.publication_comment.updated_at IS 'Update Date';
COMMENT ON COLUMN fellowship.publication_comment.updated_by IS 'Update User Name';
COMMENT ON TABLE fellowship.publication_comment IS 'Comments and Encouragements on Fellowship publications (ROO-133); readable only through the publication''s audience';
CREATE TABLE fellowship.publication_prayer (
	publication_id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	id UUID DEFAULT uuidv7() NOT NULL, 
	created_by_id UUID, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	updated_by_id UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	CONSTRAINT pk_publication_prayer PRIMARY KEY (id), 
	CONSTRAINT uq_publication_prayer_publication_id_user_id UNIQUE (publication_id, user_id), 
	CONSTRAINT fk_publication_prayer_publication_id_publication FOREIGN KEY(publication_id) REFERENCES fellowship.publication (id) ON DELETE CASCADE, 
	CONSTRAINT fk_publication_prayer_user_id_user FOREIGN KEY(user_id) REFERENCES app."user" (id) ON DELETE CASCADE
);
CREATE INDEX ix_publication_prayer_user_id ON fellowship.publication_prayer (user_id);
COMMENT ON COLUMN fellowship.publication_prayer.publication_id IS 'FK to fellowship.publication (a Prayer request)';
COMMENT ON COLUMN fellowship.publication_prayer.user_id IS 'End user who prayed; account deletion deletes the row';
COMMENT ON COLUMN fellowship.publication_prayer.id IS 'Primary Key';
COMMENT ON COLUMN fellowship.publication_prayer.created_by_id IS 'Create User ID';
COMMENT ON COLUMN fellowship.publication_prayer.created_at IS 'Create Date';
COMMENT ON COLUMN fellowship.publication_prayer.created_by IS 'Create User Name';
COMMENT ON COLUMN fellowship.publication_prayer.updated_by_id IS 'Update User ID';
COMMENT ON COLUMN fellowship.publication_prayer.updated_at IS 'Update Date';
COMMENT ON COLUMN fellowship.publication_prayer.updated_by IS 'Update User Name';
COMMENT ON TABLE fellowship.publication_prayer IS 'Prayer acknowledgements on Prayer requests (ROO-133), unique per End user and request';
```

Downgrade (reverse order; restoring the old `ck_publication_kind` fails while Prayer requests exist, which is intended. Delete or convert them first):

```sql
DROP TABLE fellowship.publication_prayer;
DROP TABLE fellowship.publication_comment;
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_answer_note_answered_only;
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_answered_at_matches_outcome;
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_prayer_outcome;
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_prayer_outcome_prayer_only;
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_kind;
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_kind CHECK (kind IN ('post', 'share', 'announcement'));
ALTER TABLE fellowship.publication DROP COLUMN answer_note;
ALTER TABLE fellowship.publication DROP COLUMN answered_at;
ALTER TABLE fellowship.publication DROP COLUMN prayer_outcome;
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_prayer_and_comments"`
2. Review the revision. It should add the three columns, the four new CHECKs, a drop + re-create of `ck_publication_kind` (with `'prayer'`; the downgrade restores the old list), both tables with their FKs, the unique constraint, the three indexes, and the comments.
3. Check the kind CHECK really changed:
   `SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_publication_kind';` → must list `'prayer'`.
4. Apply to an isolated validation database: `uv run alembic upgrade head`, then `downgrade -1` and `upgrade head` again. `uv run alembic check` → no new operations.
5. Run the real-database tests. They **skip** until the schema exists:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q -rs` → no skips.
6. Smoke with End users A (Owner), B (Group Leader of Group G), C (Member of G), and D (Member of another Group):
   - C: `POST /api/v1/fellowships/{id}/publications` `{"kind": "prayer", "body": "…", "audience": {"scope": "groups", "group_ids": ["<G>"]}}` → `prayer.outcome: "ongoing"`, `prayerCount: 0`
   - B: `PUT …/publications/<P>/prayed` twice → `prayerCount: 1` both times; `SELECT count(*) FROM fellowship.publication_prayer WHERE publication_id = '<P>'` → `1`
   - B: `POST …/publications/<P>/comments` `{"body": "Praying"}` → `201`; C: `GET …/comments` → B's comment
   - D: `GET …/publications/<P>/comments` → `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`
   - C: `PUT …/publications/<P>/prayer-outcome` `{"outcome": "answered", "answer_note": "Thank you"}` → still `status: "active"`; B: `PUT …/prayed` → `200` (already prayed); A: `PUT …/prayed` → `409 FELLOWSHIP_PRAYER_ANSWERED`
   - A: transfer C to another Group → C: `GET …/publications/<P>` → `commentCount: null`; C: `GET …/comments` → `403 FELLOWSHIP_PERMISSION_DENIED`
   - A: archive G → A: `POST …/comments` → `409 FELLOWSHIP_GROUP_ARCHIVED`

## Deployment order

1. Apply this migration before deploying ROO-133 code. The ROO-133 list query reads the new columns, so the code fails on the old schema.
2. Deploy ROO-133.
3. Do not claim comment or prayer notifications are live (author notification preferences belong to the notification tickets).

## For later tickets

- **ROO-135 (Gatherings):** add the kind to the ORM CHECK and to `PublicationKind`; autogenerate re-creates `ck_publication_kind`. Comments work unchanged. Decide whether Gatherings are in `PUBLIC_PUBLICATION_KINDS`.
- **ROO-139 (public reads):** use `may_publish_publicly` for the public-publishing check. Prayer requests and Shares are refused there. The reduced public representation must omit comments, `commentCount`, and anything about who prayed.
- **ROO-145 (moderation):** there is no manager hide for single comments yet; `publication_comment.status` will need a `hidden` value; autogenerate re-creates its CHECK.
- **ROO-148 (account deletion):** comments and prayer rows cascade from `app.user`. Prayer requests are deleted like Posts and Shares (author FK on `publication` is SET NULL, so the deletion service must delete them explicitly; their comments and prayer rows then cascade).

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Listing who prayed, "un-pray", comment editing, replies
