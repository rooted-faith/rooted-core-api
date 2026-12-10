# Human Alembic checklist — Gathering address or map-link destinations (ROO-236)

Agents must **not** add, modify, or delete files under `alembic/versions/`. The ORM is on the feature branch; this delta needs a human-authored revision on top of the current head.

## Status

**Revision not generated yet.** The reference DDL below was checked on a throwaway database migrated to the current head: after applying it, `alembic check` reported no operations for this delta. Its only remaining item was a column comment on `fellowship.invitation.name` (ROO-221). That drift was already there and is not part of this ticket. The downgrade DDL was also applied and re-upgraded there. On that database, the Fellowship real-database tests passed (224 passed, 16 skipped for other tickets' reasons). Code-only checks do not prove a shared database is ready. Run the steps below on each environment.

**Hard prerequisite:** this code reads `destination_map_url` on **every** Gathering read (detail, lists, rules, occurrences, public reads). Without the column, those reads fail. Apply the migration before deploying.

## Goal

A physical destination is either an **address** or a **map link**: a display name plus an official Google Maps or Apple Maps share URL, with no address. Persist link mode in all three destination holders, keep existing rows as address destinations, and keep the online/hybrid rules enforced. HTTP contract: [docs/api/fellowship-publications.md](../api/fellowship-publications.md#gatherings).

## Schema changes (ORM in `portal/models/fellowship/publication.py`)

Same change on `fellowship.publication_gathering` (series-starting arrangement), `fellowship.gathering_rule_version` (dated rules), and `fellowship.gathering_occurrence_exception` (occurrence overrides):

1. **New nullable column `destination_map_url TEXT`.** The link exactly as the organizer sent it (trimmed). The API caps it at 2048 characters. No mode column: the mode is whichever of `destination_map_url` / `destination_address` is set, so no existing row has to be rewritten.
2. **Replaced CHECKs.** Each is renamed so autogenerate drops the old one and creates the new one. A changed body under the **same** name would not be detected:

   | Table | Dropped | Added |
   | --- | --- | --- |
   | `publication_gathering`, `gathering_rule_version` | `…_destination_matches_format`: in-person/hybrid ⇔ address | `…_physical_destination_matches_format`: in-person/hybrid ⇔ address **or** map link |
   | `publication_gathering`, `gathering_rule_version` | `…_destination_name_needs_address` | `…_destination_name_needs_place`: a name needs an address or a map link |
   | `gathering_occurrence_exception` | `…_cancelled_no_overrides` | `…_cancelled_has_no_overrides`: also requires `destination_map_url IS NULL` on a cancelled row |
   | `gathering_occurrence_exception` | `…_dest_name_needs_address` | `…_dest_name_needs_place` |

3. **New CHECKs** on all three tables: `…_destination_single_mode` (`dest_single_mode` on the exception table, to stay within 63 characters): address and map link never both set. `…_map_link_needs_name`: a map link always has a display name.
4. **Unchanged:** `online_url_matches_format`, `coordinates_paired`, `coordinates_need_address` (so a map link can never carry coordinates), and the latitude/longitude ranges.
5. **Column comments:** new on `destination_map_url`. Updated on `destination_address`.

**No data backfill.** Existing rows have `destination_map_url = NULL` and already satisfy every new CHECK: they read as `address` destinations with their address, name, and any stored coordinates unchanged. Nothing is geocoded, rewritten, or removed.

Reference DDL (what autogenerate should produce; it may order operations differently):

```sql
ALTER TABLE fellowship.publication_gathering ADD COLUMN destination_map_url TEXT;
COMMENT ON COLUMN fellowship.publication_gathering.destination_map_url IS 'Link mode (ROO-236): official Google/Apple Maps https share link as pasted; never fetched';
COMMENT ON COLUMN fellowship.publication_gathering.destination_address IS 'Address mode: readable address; null in link mode';
ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_destination_matches_format;
ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_destination_name_needs_address;
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_physical_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL OR destination_map_url IS NOT NULL));
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_destination_single_mode CHECK (destination_address IS NULL OR destination_map_url IS NULL);
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_map_link_needs_name CHECK (destination_map_url IS NULL OR destination_name IS NOT NULL);
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_destination_name_needs_place CHECK (destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL);

ALTER TABLE fellowship.gathering_rule_version ADD COLUMN destination_map_url TEXT;
COMMENT ON COLUMN fellowship.gathering_rule_version.destination_map_url IS 'Link mode (ROO-236): official Google/Apple Maps https share link as pasted; never fetched';
COMMENT ON COLUMN fellowship.gathering_rule_version.destination_address IS 'Address mode: readable address; null in link mode';
ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_destination_matches_format;
ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_destination_name_needs_address;
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_physical_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL OR destination_map_url IS NOT NULL));
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_destination_single_mode CHECK (destination_address IS NULL OR destination_map_url IS NULL);
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_map_link_needs_name CHECK (destination_map_url IS NULL OR destination_name IS NOT NULL);
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_destination_name_needs_place CHECK (destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL);

ALTER TABLE fellowship.gathering_occurrence_exception ADD COLUMN destination_map_url TEXT;
COMMENT ON COLUMN fellowship.gathering_occurrence_exception.destination_map_url IS 'override map-share link (link mode, ROO-236)';
COMMENT ON COLUMN fellowship.gathering_occurrence_exception.destination_address IS 'override readable address (address mode)';
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_cancelled_no_overrides;
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_dest_name_needs_address;
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_cancelled_has_no_overrides CHECK ((kind = 'cancelled') = (start_date IS NULL AND start_time IS NULL AND format IS NULL AND destination_address IS NULL AND destination_map_url IS NULL AND online_url IS NULL));
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_dest_single_mode CHECK (destination_address IS NULL OR destination_map_url IS NULL);
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_map_link_needs_name CHECK (destination_map_url IS NULL OR destination_name IS NOT NULL);
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_dest_name_needs_place CHECK (destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL);
```

Downgrade (re-adds the old CHECKs, then drops the column):

```sql
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_dest_name_needs_place;
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_map_link_needs_name;
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_dest_single_mode;
ALTER TABLE fellowship.gathering_occurrence_exception DROP CONSTRAINT ck_gathering_occurrence_exception_cancelled_has_no_overrides;
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_dest_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL);
ALTER TABLE fellowship.gathering_occurrence_exception ADD CONSTRAINT ck_gathering_occurrence_exception_cancelled_no_overrides CHECK ((kind = 'cancelled') = (start_date IS NULL AND start_time IS NULL AND format IS NULL AND destination_address IS NULL AND online_url IS NULL));
COMMENT ON COLUMN fellowship.gathering_occurrence_exception.destination_address IS 'override readable address';
ALTER TABLE fellowship.gathering_occurrence_exception DROP COLUMN destination_map_url;

ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_destination_name_needs_place;
ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_map_link_needs_name;
ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_destination_single_mode;
ALTER TABLE fellowship.gathering_rule_version DROP CONSTRAINT ck_gathering_rule_version_physical_destination_matches_format;
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_destination_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL);
ALTER TABLE fellowship.gathering_rule_version ADD CONSTRAINT ck_gathering_rule_version_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL));
COMMENT ON COLUMN fellowship.gathering_rule_version.destination_address IS 'Readable address; set exactly for in_person and hybrid';
ALTER TABLE fellowship.gathering_rule_version DROP COLUMN destination_map_url;

ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_destination_name_needs_place;
ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_map_link_needs_name;
ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_destination_single_mode;
ALTER TABLE fellowship.publication_gathering DROP CONSTRAINT ck_publication_gathering_physical_destination_matches_format;
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_destination_name_needs_address CHECK (destination_name IS NULL OR destination_address IS NOT NULL);
ALTER TABLE fellowship.publication_gathering ADD CONSTRAINT ck_publication_gathering_destination_matches_format CHECK ((format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL));
COMMENT ON COLUMN fellowship.publication_gathering.destination_address IS 'Readable address; set exactly for in_person and hybrid';
ALTER TABLE fellowship.publication_gathering DROP COLUMN destination_map_url;
```

The downgrade should fail while any link-mode row exists: re-adding `…_destination_matches_format` rejects an in-person row with no address. Before downgrading, change those Gatherings, rules, and exceptions to address destinations, or delete them. Do not invent addresses for them.

## Suggested steps

1. `uv run alembic revision --autogenerate -m "add_fellowship_gathering_map_link_destinations"`
2. Review the revision. Per table: `add_column` `destination_map_url`, the comment change on `destination_address`, two (exception table: two) `drop_constraint`s, and four new `create_check_constraint`s. Make sure `add_column` comes **before** the new CHECKs that reference it. It must touch no other table. Leave out the unrelated `invitation.name` comment change unless you mean to ship it.
3. Apply to an isolated validation database: `uv run alembic upgrade head`, `downgrade -1`, `upgrade head`. Then `uv run alembic check` → no operations for these three tables.
4. Run the real-database tests. The tests that read Gatherings **skip** until the column exists (`skip_unless_gathering_map_links`):
   `uv run pytest tests/infrastructure/persistence/repositories -q -rs`
5. Smoke, with `GATHERING_MAP_LINKS_ENABLED=true` on that environment only. Owner A publishes to the Fellowship:
   - `POST …/publications` with `gathering.destination = {"mode": "link", "name": "Church, room 3F", "map_url": "https://maps.app.goo.gl/<id>"}` → `201`, `destination.mode = "link"`, `address: null`, `mapUrl` unchanged.
   - The same with `map_url: "https://example.com/maps"` → `400 FELLOWSHIP_INVALID_GATHERING`.
   - `PUT` it back to `{"mode": "address", "address": "1 Main St"}` → `mapUrl: null`. Then `SELECT destination_address, destination_map_url FROM fellowship.publication_gathering WHERE publication_id = '<id>'` → `('1 Main St', NULL)`.
   - An existing pre-ROO-236 Gathering reads `"mode": "address"` with its address and any coordinates unchanged.
   - With the flag `false`, the link publish → `400 FELLOWSHIP_GATHERING_MAP_LINKS_DISABLED`.

## Rollout

Link-mode destinations return `address: null`. Apps from before ROO-235 decode `address` as a required string (`rooted_flutter/lib/features/fellowship/domain/gathering_occurrence.dart`), so one link-mode Gathering would break their Gathering screens. Writes are therefore gated:

1. **Migrate** (above), then **deploy ROO-236** with `GATHERING_MAP_LINKS_ENABLED=false` (the default) on stg and prod. Old Apps see only additive keys (`mode`, `mapUrl`) on address destinations. Their requests without `mode` keep working.
2. **Integrate ROO-235** against dev (or any environment) with `GATHERING_MAP_LINKS_ENABLED=true`.
3. **Per environment**, after a ROO-235 build ships: raise that environment's minimum supported build to it on both platforms, with enforcement on ([docs/operations/app-support-policy.md](../operations/app-support-policy.md)). Only then set `GATHERING_MAP_LINKS_ENABLED=true` and restart. Enabling it first would let a new App create link destinations that older, still-supported Apps cannot read.
4. Setting it back to `false` refuses every link-mode write, including re-sending a stored link: organizers can then edit such a Gathering (even just its title), or change its rules and occurrences with a link, only by switching it to an address. Stored link destinations stay and are still returned. Treat `false` after `true` as an emergency stop, not a routine toggle.

Set the variable to `true` or `false`. An empty value fails startup, like every other boolean setting.

## Out of scope

- Editing `alembic/versions/**` in an agent PR
- Fetching, expanding, or geocoding map links; map previews; place search
- Flutter changes (ROO-235) and rooted-docs synchronization (a separate follow-up; ROO-152 is done)
