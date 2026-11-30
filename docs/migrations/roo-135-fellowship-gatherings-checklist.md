# Human Alembic checklist — Gatherings, locations, and RSVPs (ROO-135)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `306380eca910` (ROO-133).

## Status

**Revision generated:** `alembic/versions/2026_11_29_1812-a0a00cb52025.py` (revises `306380eca910`). Autogenerate reported both new tables, the two RSVP indexes, the `kind` comment, and the changed `ck_publication_kind` (through the `env.py` hook). Its `upgrade()` matches the revision the agent had validated on an isolated copy. On the local database it upgraded, downgraded, and upgraded again cleanly. `alembic check` reported no new upgrade operations, and `ck_publication_kind` lists `'gathering'`. All 96 real-PostgreSQL Fellowship tests passed with none skipped, including `tests/infrastructure/persistence/repositories/fellowship/test_fellowship_gathering_repository.py`. The manual smoke run (step 7) was deferred to the ROO-136 App acceptance. On a database without this revision, the gathering tests skip, and any route that publishes, reads, or answers a Gathering fails.

## Goal

Persist Gatherings as a publication kind with a weekly or one-time arrangement in its own IANA time zone, an in-person/online/hybrid location, and one current RSVP per End user for One-time gatherings only. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md#gatherings).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

1. **`fellowship.publication`** (existing):
   - `ck_publication_kind` gains `'gathering'`. The ROO-133 `env.py` hook detects it and emits a drop + re-create in both directions:
     ```
     Detected changed check constraint 'ck_publication_kind' on table 'publication': allowed values added: 'gathering'
     ```
   - Comment changes on `kind` and on the table.
   - No new columns. Gatherings use `title` (their name, required by the service), `body`, the audience, status, and comments as they are.
2. **New table `fellowship.publication_gathering`**, one row per Gathering (audit mixin; no soft delete, as it follows its publication):
   - Composite FK `(publication_id, fellowship_id)` → `fellowship.publication (id, fellowship_id)` ON DELETE CASCADE, explicitly named `fk_publication_gathering_publication_id_fellowship_id`. The convention name would be 65 characters, over PostgreSQL's 63-character limit. **The database refuses an arrangement filed under another Fellowship.**
   - `uq_publication_gathering_publication_id`: at most one arrangement per publication.
   - Wall-clock columns: `schedule`, `time_zone` (IANA name), `weekday` (Regular only), `start_date` (One-time only), `start_time` (`TIME WITHOUT TIME ZONE`). **No UTC column**: daylight saving must not move the local time. The API computes `startsAt` at read time.
   - Location columns: `format`, `destination_name`, `destination_address`, `latitude`, `longitude`, `online_url`.
   - CHECKs (autogenerate emits all of them):
     - `ck_publication_gathering_schedule`: `regular | one_time`. `ck_publication_gathering_format`: `in_person | online | hybrid`. `ck_publication_gathering_weekday`: `monday` … `sunday`.
     - `ck_publication_gathering_weekday_regular_only` and `ck_publication_gathering_start_date_one_time_only`: each schedule has exactly its own date field.
     - `ck_publication_gathering_destination_matches_format`: an address exactly for `in_person` and `hybrid`. `ck_publication_gathering_online_url_matches_format`: a link exactly for `online` and `hybrid`. Hybrid therefore always has both.
     - `ck_publication_gathering_destination_name_needs_address`, `ck_publication_gathering_coordinates_need_address`, and `ck_publication_gathering_coordinates_paired` (latitude and longitude both or neither).
     - `ck_publication_gathering_latitude_range` (`abs(latitude) <= 90`) and `ck_publication_gathering_longitude_range` (`abs(longitude) <= 180`). Written with `abs()` on purpose. PostgreSQL stores a negative literal quoted (`('-90'::integer)`), and the ROO-133 `env.py` hook compares quoted values. With `BETWEEN -90 AND 90`, `alembic check` would report these two CHECKs as changed forever.
3. **New table `fellowship.gathering_rsvp`** (audit mixin):
   - `publication_id` FK → `fellowship.publication` ON DELETE CASCADE.
   - `user_id` FK → `app.user` ON DELETE **CASCADE**: account deletion removes the person's answers.
   - `membership_id` FK → `fellowship.membership` ON DELETE CASCADE, NOT NULL: the membership the answer was given under. Counts join on it with `is_deleted = false`, so leaving stops an answer counting and a rejoin (a new membership row) does not revive it. A new answer after rejoining overwrites the row and its `membership_id`.
   - `answer` CHECK `attending | uncertain | unavailable`, and `answered_at`.
   - **Unique `uq_gathering_rsvp_publication_id_user_id`**: one current answer per person. The repository upserts on it (`ON CONFLICT DO UPDATE`), so a new answer replaces the old one and concurrent answers leave one row.
   - Indexes `ix_gathering_rsvp_user_id` and `ix_gathering_rsvp_membership_id`.

No new system settings. No data backfill: no Gathering exists before this revision.

**New runtime dependency:** `tzdata` (in `pyproject.toml`/`uv.lock`). The Docker image is `python:3.14-alpine`, which has no system time-zone database. Without the package, every IANA name would be refused.

Reference DDL (what autogenerate produced and the validation database applied; column comments omitted here, as autogenerate emits them from the ORM):

```sql
CREATE TABLE fellowship.gathering_rsvp (
    id UUID DEFAULT uuidv7() NOT NULL,
    publication_id UUID NOT NULL,
    user_id UUID NOT NULL,
    membership_id UUID NOT NULL,
    answer VARCHAR(16) NOT NULL,
    answered_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    CONSTRAINT pk_gathering_rsvp PRIMARY KEY (id),
    CONSTRAINT ck_gathering_rsvp_answer CHECK (answer IN ('attending', 'uncertain', 'unavailable')),
    CONSTRAINT fk_gathering_rsvp_membership_id_membership FOREIGN KEY(membership_id) REFERENCES fellowship.membership (id) ON DELETE CASCADE,
    CONSTRAINT fk_gathering_rsvp_publication_id_publication FOREIGN KEY(publication_id) REFERENCES fellowship.publication (id) ON DELETE CASCADE,
    CONSTRAINT fk_gathering_rsvp_user_id_user FOREIGN KEY(user_id) REFERENCES app."user" (id) ON DELETE CASCADE,
    CONSTRAINT uq_gathering_rsvp_publication_id_user_id UNIQUE (publication_id, user_id)
);
COMMENT ON TABLE fellowship.gathering_rsvp IS 'RSVPs to One-time gatherings (ROO-135), one current answer per End user; Regular gatherings never have rows';
CREATE INDEX ix_gathering_rsvp_membership_id ON fellowship.gathering_rsvp (membership_id);
CREATE INDEX ix_gathering_rsvp_user_id ON fellowship.gathering_rsvp (user_id);

CREATE TABLE fellowship.publication_gathering (
    id UUID DEFAULT uuidv7() NOT NULL,
    publication_id UUID NOT NULL,
    fellowship_id UUID NOT NULL,
    schedule VARCHAR(16) NOT NULL,
    time_zone VARCHAR(64) NOT NULL,
    weekday VARCHAR(9),
    start_date DATE,
    start_time TIME WITHOUT TIME ZONE NOT NULL,
    format VARCHAR(16) NOT NULL,
    destination_name VARCHAR(120),
    destination_address VARCHAR(300),
    latitude FLOAT,
    longitude FLOAT,
    online_url TEXT,
    created_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(64) NOT NULL,
    updated_by_id UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_by VARCHAR(64) NOT NULL,
    CONSTRAINT pk_publication_gathering PRIMARY KEY (id),
    CONSTRAINT ck_publication_gathering_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL)),
    CONSTRAINT ck_publication_gathering_online_url_matches_format CHECK ((format IN ('online', 'hybrid')) = (online_url IS NOT NULL)),
    CONSTRAINT ck_publication_gathering_start_date_one_time_only CHECK ((schedule = 'one_time') = (start_date IS NOT NULL)),
    CONSTRAINT ck_publication_gathering_weekday_regular_only CHECK ((schedule = 'regular') = (weekday IS NOT NULL)),
    CONSTRAINT ck_publication_gathering_format CHECK (format IN ('in_person', 'online', 'hybrid')),
    CONSTRAINT ck_publication_gathering_schedule CHECK (schedule IN ('regular', 'one_time')),
    CONSTRAINT ck_publication_gathering_weekday CHECK (weekday IS NULL OR weekday IN ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')),
    CONSTRAINT ck_publication_gathering_coordinates_paired CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CONSTRAINT ck_publication_gathering_destination_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_publication_gathering_latitude_range CHECK (latitude IS NULL OR abs(latitude) <= 90),
    CONSTRAINT ck_publication_gathering_coordinates_need_address CHECK (latitude IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_publication_gathering_longitude_range CHECK (longitude IS NULL OR abs(longitude) <= 180),
    CONSTRAINT fk_publication_gathering_publication_id_fellowship_id FOREIGN KEY(publication_id, fellowship_id) REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT uq_publication_gathering_publication_id UNIQUE (publication_id)
);
COMMENT ON TABLE fellowship.publication_gathering IS 'Gathering arrangement (ROO-135), one per Gathering publication; occurrence exceptions and dated rule changes are ROO-137';

COMMENT ON COLUMN fellowship.publication.kind IS 'post|share|announcement|prayer|gathering';
COMMENT ON TABLE fellowship.publication IS 'Fellowship Post, Share, Announcement, Prayer request, or Gathering; audience is fixed at publication (ADR 0017)';
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_kind;
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_kind CHECK (kind IN ('post', 'share', 'announcement', 'prayer', 'gathering'));
```

Downgrade (restoring the old `ck_publication_kind` fails while Gatherings exist, which is intended. Delete them first):

```sql
ALTER TABLE fellowship.publication DROP CONSTRAINT ck_publication_kind;
ALTER TABLE fellowship.publication ADD CONSTRAINT ck_publication_kind CHECK (kind IN ('post', 'share', 'announcement', 'prayer'));
COMMENT ON TABLE fellowship.publication IS 'Fellowship Post, Share, Announcement, or Prayer request; audience is fixed at publication (ADR 0017)';
COMMENT ON COLUMN fellowship.publication.kind IS 'post|share|announcement|prayer';
DROP TABLE fellowship.publication_gathering;
DROP INDEX fellowship.ix_gathering_rsvp_user_id;
DROP INDEX fellowship.ix_gathering_rsvp_membership_id;
DROP TABLE fellowship.gathering_rsvp;
```

## Suggested steps

1. `uv sync` (installs `tzdata`).
2. `uv run alembic revision --autogenerate -m "add_fellowship_gatherings"`
3. Review the revision. It should create both tables with all their CHECKs, FKs, the two unique constraints, and the two RSVP indexes. It should also drop and re-create `ck_publication_kind` with `'gathering'` (the downgrade restores the old list) and change the two comments on `publication`.
4. Check the kind CHECK really changed:
   `SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_publication_kind';` → must list `'gathering'`.
5. Apply to an isolated validation database: `uv run alembic upgrade head`, then `downgrade -1` and `upgrade head` again. `uv run alembic check` → no new operations. If it reports the latitude/longitude range CHECKs as changed, the ORM lost its `abs()` form (see above).
6. Run the real-database tests. They **skip** until the schema exists:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q -rs` → no skips.
7. Smoke with End users A (Owner), B (Group Leader of Group G), C (Member of G), and D (Member of another Group):
   - B: `POST /api/v1/fellowships/{id}/publications` `{"kind": "gathering", "title": "Friday fellowship", "body": "…", "audience": {"scope": "groups", "group_ids": ["<G>"]}, "gathering": {"schedule": "regular", "time_zone": "Asia/Taipei", "weekday": "friday", "start_time": "19:30", "format": "hybrid", "destination": {"address": "1 Main St"}, "online": {"url": "https://meet.example.com/abc"}}}` → `201`, `rsvp: null`, `viewer.canRsvp: false`, `destination.coordinates: null`
   - C: `PUT …/publications/<R>/rsvp` `{"answer": "attending"}` → `400 FELLOWSHIP_NOT_A_ONE_TIME_GATHERING`
   - C: the same publish → `403 FELLOWSHIP_PERMISSION_DENIED` (Members do not organize)
   - B: publish `{"schedule": "one_time", "time_zone": "America/New_York", "start_date": "2027-07-04", "start_time": "10:00", "format": "in_person", "destination": {"address": "1 Main St"}}` → `startsAt: "2027-07-04T14:00:00Z"`, `rsvp.counts` all `0`
   - C: `PUT …/rsvp` `attending`, then `uncertain` → `rsvp.counts.uncertain: 1`, `attending: 0`; `SELECT count(*) FROM fellowship.gathering_rsvp WHERE publication_id = '<O>'` → `1`
   - D: `GET …/publications/<O>` → `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`
   - A: `GET …/publications?kind=gathering&gathering_schedule=one_time` → only `<O>`

## Deployment order

1. Apply this migration before deploying ROO-135 code. Publishing or reading a Gathering on the old schema fails (no table, and the old kind CHECK refuses `gathering`). Other kinds keep working, because their reads touch the gathering tables only when a Gathering is on the page.
2. Deploy ROO-135 (the image now includes `tzdata`).
3. Do not claim One-time-gathering or schedule-change notifications are live (ROO-143, ROO-150).

## For later tickets

- **ROO-137 (occurrence exceptions and dated rule changes):** now implemented in the ORM, service, and routes on the branch; needs its own human revision — see [roo-137-gathering-occurrence-changes-checklist.md](roo-137-gathering-occurrence-changes-checklist.md). `publication_gathering` stays the series-starting arrangement; dated rule versions and exceptions are the separate `fellowship.gathering_rule_version` and `fellowship.gathering_occurrence_exception` tables, keyed by inclusive effective date / original occurrence date. Regular PUT no longer rewrites `weekday`/`start_time` in place (`FELLOWSHIP_USE_GATHERING_CHANGE`). RSVP stays refused for Regular gatherings and their occurrences.
- **ROO-139 (public reads):** `may_publish_publicly` now accepts Gatherings. The reduced representation may reuse the `gathering` object (schedule, time zone, destination, join link) and must omit `rsvp`, comments, and `commentCount`.
- **ROO-148 (account deletion):** Gatherings are retained like Announcements (author FK is SET NULL; the deletion service must keep them and show "此帳號已刪除"). RSVP rows cascade from `app.user`.
- **Address resolution:** the server stores only client-supplied coordinates. A server-side geocoder would need provider credentials and its own ticket. It must still store nothing when resolution fails.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Listing who answered, clearing an answer, RSVP deadlines, capacity, end times
- Recurrence other than weekly
