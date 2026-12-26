# Human Alembic checklist for Reflection questions and answers (`devotion.reflection_*`, ROO-447)

Agents must **not** add, modify, or delete files under `alembic/versions/`. ROO-450 owns authoring and applying this revision.

## Status

**Waiting for the human revision.** Deploy the migration **before** the ROO-447 code. Daily lesson reads, response saves, the Journal timeline, Journey review, and Devotion authoring all query these tables, so without them those routes fail with `500`.

## Schema change (ORM in `portal/models/devotion/devotion.py`)

Three new tables in the existing `devotion` schema ([ADR 0019](../adr/0019-normalize-reflection-questions-translations-and-answers.md)). Nothing existing changes: keep `devotion.translations.reflect` and `devotion.lesson_notes.reflect_answers`.

```sql
CREATE TABLE devotion.reflection_questions (
    id UUID DEFAULT uuidv7() NOT NULL,
    devotion_id UUID NOT NULL,
    position INTEGER NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    CONSTRAINT pk_reflection_questions PRIMARY KEY (id),
    CONSTRAINT ck_reflection_questions_position CHECK (position >= 1),
    CONSTRAINT uq_reflection_questions_devotion_id_position UNIQUE (devotion_id, position) DEFERRABLE INITIALLY IMMEDIATE,
    CONSTRAINT fk_reflection_questions_devotion_id_devotions FOREIGN KEY (devotion_id) REFERENCES devotion.devotions (id) ON DELETE CASCADE
);

CREATE TABLE devotion.reflection_question_translations (
    id UUID DEFAULT uuidv7() NOT NULL,
    question_id UUID NOT NULL,
    locale_id UUID NOT NULL,
    prompt TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    CONSTRAINT pk_reflection_question_translations PRIMARY KEY (id),
    CONSTRAINT uq_reflection_question_translations_question_id_locale_id UNIQUE (question_id, locale_id),
    CONSTRAINT fk_reflection_question_translations_question_id_reflect_1a96 FOREIGN KEY (question_id) REFERENCES devotion.reflection_questions (id) ON DELETE CASCADE,
    CONSTRAINT fk_reflection_question_translations_locale_id_system_locale FOREIGN KEY (locale_id) REFERENCES public.system_locale (id)
);
CREATE INDEX ix_reflection_question_translations_locale_id ON devotion.reflection_question_translations (locale_id);

CREATE TABLE devotion.reflection_answers (
    id UUID DEFAULT uuidv7() NOT NULL,
    lesson_note_id UUID NOT NULL,
    question_id UUID NOT NULL,
    answer TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    CONSTRAINT pk_reflection_answers PRIMARY KEY (id),
    CONSTRAINT uq_reflection_answers_lesson_note_id_question_id UNIQUE (lesson_note_id, question_id),
    CONSTRAINT fk_reflection_answers_lesson_note_id_lesson_notes FOREIGN KEY (lesson_note_id) REFERENCES devotion.lesson_notes (id) ON DELETE CASCADE,
    CONSTRAINT fk_reflection_answers_question_id_reflection_questions FOREIGN KEY (question_id) REFERENCES devotion.reflection_questions (id)
);
CREATE INDEX ix_reflection_answers_question_id ON devotion.reflection_answers (question_id);
```

Column and table comments come from the ORM.

- **`DEFERRABLE INITIALLY IMMEDIATE` is required.** It lets one `UPDATE` swap positions (ROO-449). It also means `ON CONFLICT (devotion_id, position)` cannot be used.
- **`reflection_answers.question_id` has no `ON DELETE` on purpose.** Removing authored content must never erase a reader's private answer.
- **`…_reflect_1a96` is not a typo.** Alembic writes the full convention name. SQLAlchemy shortens it to PostgreSQL's 63-character limit.
- **No upper limit on `position`.** The legacy translation write accepts any number of prompts. ROO-449 enforces one to three.
- **No table links an answer to the scheduled Devotion.** The database rejects an unknown question and a second answer to the same question. The API must check that a question belongs to the date's lesson.

## Steps

1. `uv run alembic revision --autogenerate -m "add_reflection_questions"`
2. Review it against the DDL above. Confirm `deferrable=True, initially='IMMEDIATE'`. Drop the unrelated comment change on `fellowship.invitation.name`.
3. On a disposable PostgreSQL 18 database run `upgrade head`, `check`, `downgrade -1`, and `upgrade head`.
4. Seed the three launch locales (`uv run python -m portal.cli.main init-locales` on an empty database) and at least one active English Bible version with the book `JHN`. Run these and require no skips:
   ```bash
   uv run pytest -rs tests/routers/apis/v1/test_devotion_reflections.py \
     tests/infrastructure/persistence/repositories/devotion \
     tests/infrastructure/persistence/repositories/journal/test_timeline_repository.py
   ```
5. Update the Status section with the revision file name.

## Existing data

No backfill. Content and responses written before the migration exist only in JSONB:

- Legacy fields (`reflect`, `reflects`, `reflectPrompts`) keep working from JSONB.
- New fields (`questions`, `answers`) are empty until the content is saved or imported again. The separate pre-launch reset and reimport covers this.
- Saving one locale of an old Devotion normalizes only that locale. Save every locale, or reimport.

## Rollback

Legacy writes still fill both JSONB columns, so the previous code reads everything saved through them. Roll back the code first and keep the tables. A downgrade destroys question IDs and normalized answers.
