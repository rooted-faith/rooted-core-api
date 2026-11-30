# Human Alembic checklist — Gathering occurrence exceptions and dated rule changes (ROO-137)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of `a0a00cb52025` (ROO-135).

## Status

**Revision generated:** `alembic/versions/2026_11_29_1902-e3fe501edc90.py` (revises `a0a00cb52025`). Autogenerate created both tables with CHECKs (short names so `ck_{table}_{name}` stays ≤ 63 characters), composite FKs, uniques, and indexes, plus the `publication_gathering` comment update. Local round-trip (`upgrade` / `downgrade -1` / `upgrade`) succeeded; `alembic check` reported no new upgrade operations. Fellowship infrastructure tests: 98 passed with none skipped. On a database without this revision, the occurrence and rule routes fail (missing tables); publishing, reading, editing, and RSVP for existing Gatherings keep working.

## Goal

Persist dated weekly rule versions and single-occurrence exceptions for Regular gatherings, so the series-starting arrangement on `fellowship.publication_gathering` can be amended from an effective date and individual occurrences rescheduled, re-located, cancelled, or restored. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md#occurrences-exceptions-and-dated-rules-regular-gatherings-roo-137).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

No change to existing tables. `fellowship.publication_gathering` remains the series-starting arrangement (the rule in force before the earliest version). Two new tables are added, both with the audit mixin and no soft delete (they follow their publication):

1. **New table `fellowship.gathering_rule_version`**, one row per dated rule version:
   - Composite FK `(publication_id, fellowship_id)` → `fellowship.publication (id, fellowship_id)` ON DELETE CASCADE, explicitly named `fk_gathering_rule_version_publication_id_fellowship_id` (the convention name would exceed PostgreSQL's 63-character limit). The database refuses a version filed under another Fellowship.
   - `uq_gathering_rule_version_publication_id_effective_from`: at most one version per publication per effective date. The service also refuses a conflicting later effective date before writing (`FELLOWSHIP_CONFLICTING_GATHERING_RULE`).
   - Index `ix_gathering_rule_version_publication_id_effective_from`.
   - Wall-clock columns: `effective_from` (DATE, inclusive local date), `time_zone` (IANA name), `weekday` (NOT NULL; a version is always Regular), `start_time` (`TIME WITHOUT TIME ZONE`). **No UTC column**: daylight saving must not move the local time. The API computes `startsAt` per occurrence at read time.
   - Location columns: `format`, `destination_name`, `destination_address`, `latitude`, `longitude`, `online_url`.
   - CHECKs mirror `publication_gathering` (format and weekday enums, destination/online match format, name-needs-address, coordinates paired/need-address, latitude/longitude ranges written with `abs()` so `alembic check` stays stable).
2. **New table `fellowship.gathering_occurrence_exception`**, one row per changed occurrence:
   - Composite FK `(publication_id, fellowship_id)` → `fellowship.publication (id, fellowship_id)` ON DELETE CASCADE, explicitly named `fk_gathering_occurrence_exception_publication_id_fellowship_id`.
   - `uq_gathering_occurrence_exception_publication_id_original_date`: one exception per original occurrence date. The repository upserts on it (`ON CONFLICT DO UPDATE`); restore deletes the row.
   - Index `ix_gathering_occurrence_exception_publication_id_original_date`.
   - `original_date` (DATE, stable identity), `kind` (`cancelled | override`).
   - Override columns, all nullable: `start_date` (moved local date; null means the original date), `start_time`, `format`, `destination_name`, `destination_address`, `latitude`, `longitude`, `online_url`.
   - CHECKs: `kind` enum; `format` enum when present; `ck_gathering_occurrence_exception_cancelled_no_overrides` (a cancelled row carries no override fields); `dest_name_needs_address` (short so `ck_{table}_{name}` stays ≤ 63 chars), coordinates paired/need-address, latitude/longitude ranges.

No new system settings. No data backfill: no rule version or exception exists before this revision.

Reference DDL (what autogenerate should produce; column comments omitted here, as autogenerate emits them from the ORM):

```sql
CREATE TABLE fellowship.gathering_rule_version (
    id UUID DEFAULT uuidv7() NOT NULL,
    publication_id UUID NOT NULL,
    fellowship_id UUID NOT NULL,
    effective_from DATE NOT NULL,
    time_zone VARCHAR(64) NOT NULL,
    weekday VARCHAR(9) NOT NULL,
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
    CONSTRAINT pk_gathering_rule_version PRIMARY KEY (id),
    CONSTRAINT ck_gathering_rule_version_weekday CHECK (weekday IN ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')),
    CONSTRAINT ck_gathering_rule_version_format CHECK (format IN ('in_person', 'online', 'hybrid')),
    CONSTRAINT ck_gathering_rule_version_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL)),
    CONSTRAINT ck_gathering_rule_version_online_url_matches_format CHECK ((format IN ('online', 'hybrid')) = (online_url IS NOT NULL)),
    CONSTRAINT ck_gathering_rule_version_destination_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_gathering_rule_version_coordinates_paired CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CONSTRAINT ck_gathering_rule_version_coordinates_need_address CHECK (latitude IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_gathering_rule_version_latitude_range CHECK (latitude IS NULL OR abs(latitude) <= 90),
    CONSTRAINT ck_gathering_rule_version_longitude_range CHECK (longitude IS NULL OR abs(longitude) <= 180),
    CONSTRAINT fk_gathering_rule_version_publication_id_fellowship_id FOREIGN KEY(publication_id, fellowship_id) REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT uq_gathering_rule_version_publication_id_effective_from UNIQUE (publication_id, effective_from)
);
COMMENT ON TABLE fellowship.gathering_rule_version IS 'Dated Regular gathering rule versions (ROO-137); earlier dates keep earlier arrangements';
CREATE INDEX ix_gathering_rule_version_publication_id_effective_from ON fellowship.gathering_rule_version (publication_id, effective_from);

CREATE TABLE fellowship.gathering_occurrence_exception (
    id UUID DEFAULT uuidv7() NOT NULL,
    publication_id UUID NOT NULL,
    fellowship_id UUID NOT NULL,
    original_date DATE NOT NULL,
    kind VARCHAR(16) NOT NULL,
    start_date DATE,
    start_time TIME WITHOUT TIME ZONE,
    format VARCHAR(16),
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
    CONSTRAINT pk_gathering_occurrence_exception PRIMARY KEY (id),
    CONSTRAINT ck_gathering_occurrence_exception_kind CHECK (kind IN ('cancelled', 'override')),
    CONSTRAINT ck_gathering_occurrence_exception_format CHECK (format IS NULL OR format IN ('in_person', 'online', 'hybrid')),
    CONSTRAINT ck_gathering_occurrence_exception_cancelled_no_overrides CHECK ((kind = 'cancelled') = (start_date IS NULL AND start_time IS NULL AND format IS NULL AND destination_address IS NULL AND online_url IS NULL)),
    CONSTRAINT ck_gathering_occurrence_exception_dest_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_gathering_occurrence_exception_coordinates_paired CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CONSTRAINT ck_gathering_occurrence_exception_coordinates_need_address CHECK (latitude IS NULL OR destination_address IS NOT NULL),
    CONSTRAINT ck_gathering_occurrence_exception_latitude_range CHECK (latitude IS NULL OR abs(latitude) <= 90),
    CONSTRAINT ck_gathering_occurrence_exception_longitude_range CHECK (longitude IS NULL OR abs(longitude) <= 180),
    CONSTRAINT fk_gathering_occurrence_exception_publication_id_fellowship_id FOREIGN KEY(publication_id, fellowship_id) REFERENCES fellowship.publication (id, fellowship_id) ON DELETE CASCADE,
    CONSTRAINT uq_gathering_occurrence_exception_publication_id_original_date UNIQUE (publication_id, original_date)
);
COMMENT ON TABLE fellowship.gathering_occurrence_exception IS 'Explicit Regular gathering occurrence exceptions (ROO-137); restore deletes the row';
CREATE INDEX ix_gathering_occurrence_exception_publication_id_original_date ON fellowship.gathering_occurrence_exception (publication_id, original_date);
```

Downgrade drops both tables:

```sql
DROP TABLE fellowship.gathering_occurrence_exception;
DROP TABLE fellowship.gathering_rule_version;
```

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_gathering_rule_versions_and_occurrence_exceptions"`
2. Review the revision. It should create both tables with all their CHECKs, the two composite FKs (explicitly named), the two unique constraints, and the two indexes. It must **not** touch `publication_gathering`, `publication`, or any other table.
3. Apply to an isolated validation database: `uv run alembic upgrade head`, then `downgrade -1` and `upgrade head` again. `uv run alembic check` → no new operations. If it reports the latitude/longitude range CHECKs as changed, the ORM lost its `abs()` form (see ROO-135's note).
4. Run the real-database tests. The gathering tests that touch the new tables **skip** until the schema exists:
   `uv run pytest tests/infrastructure/persistence/repositories/fellowship -q -rs`
5. Smoke with End users A (Owner) and B (Group Leader of Group G), using a Regular gathering R published to G (see ROO-135 step 7 for how to publish R):
   - A: `GET …/publications/<R>/gathering/occurrences?from=2026-03-01&to=2026-03-31` → weekly occurrences, each with `originalDate`, `startsAt`, `isCancelled: false`, `hasException: false`
   - A: `POST …/publications/<R>/gathering/occurrence-changes/preview` `{"original_date": "<a listed date>", "action": "cancel"}` → `before`/`after`, the target `isCancelled: true` in `after`; then the apply route (no `/preview`) returns the same shape
   - A: `POST …/publications/<R>/gathering/occurrence-changes` `{"original_date": "<that date>", "action": "restore"}` → `hasException: false` again; `SELECT count(*) FROM fellowship.gathering_occurrence_exception WHERE publication_id = '<R>'` → `0`
   - A: `POST …/publications/<R>/gathering/rule-changes` `{"effective_from": "2026-04-01", "time_zone": "Asia/Taipei", "weekday": "saturday", "start_time": "10:00", "format": "in_person", "destination": {"address": "1 Main St"}}` → `before` (old weekday) and `after` (Saturdays); re-posting the same effective date → `409 FELLOWSHIP_CONFLICTING_GATHERING_RULE`
   - A: `PUT …/publications/<R>` with a different `gathering` weekday → `400 FELLOWSHIP_USE_GATHERING_CHANGE`; the same arrangement with a new title → `200`
   - A: occurrence/rule routes on a One-time gathering → `400 FELLOWSHIP_NOT_A_REGULAR_GATHERING`

## Deployment order

1. Apply this migration before deploying ROO-137 code. The occurrence and rule routes fail on the old schema (no tables). Existing Gatherings keep working, because their reads touch the new tables only for the new routes.
2. Deploy ROO-137.
3. Do not claim occurrence/rule-change notifications are live (ROO-143, ROO-150).

## For later tickets

- **ROO-139 (public reads):** an occurrence's reduced representation may reuse the same occurrence fields (schedule, time zone, destination, join link) and must omit anything internal.
- **ROO-143 / ROO-150 (notifications):** changing an occurrence or the weekly rule notifies nobody yet; a client should tell the organizer that earlier answers and expectations were for the old arrangement.
- **Recurrence other than weekly, and a series end date:** out of scope here; both tables assume a weekly base rule.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Recurrence other than weekly, occurrence end times, and series end dates
- RSVP for Regular gatherings or their occurrences (always refused)
