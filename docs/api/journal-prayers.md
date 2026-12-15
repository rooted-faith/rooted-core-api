# Personal prayers and followups: HTTP contract

Contract for the signed-in End user's private **Personal prayers** (個人禱告) and their dated **Prayer followups** (禱告近況) (ROO-245, parent ROO-238). Design decisions live in [ADR 0013](../adr/0013-verify-write-local-date-from-timezone-header.md) and [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md). A Personal prayer is not a fellowship Prayer request.

All routes require a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Write routes apply `WRITE_RATE_LIMITERS`.

This slice covers the original prayer and its text followups. Status changes (answered/released and back to ongoing), archive/restore, list status filters, and whole-prayer deletion follow in ROO-246 and are not served yet.

## Rules

- **The original is the starting record.** A prayer is created with a required `title` and `body`. There is no route to edit them. Further writing is added as a followup.
- **New prayers are ongoing.** `status` starts as `ongoing` (持續禱告). The full value set is `ongoing`, `answered` (已蒙應允), `released` (已交託); only ROO-246 will change it. Clients must not send `status`.
- **Required non-whitespace text.** `title`, `body`, and followup `body` are trimmed. Empty or whitespace-only values are rejected (`400 PRAYER_TITLE_REQUIRED`, `PRAYER_BODY_REQUIRED`, `PRAYER_FOLLOWUP_BODY_REQUIRED`).
- **Dates are the writer's local day, chosen by the server.**
  - Creating a prayer and adding a followup require `X-Timezone` with a valid IANA time zone name (for example `Asia/Taipei`). Missing or invalid returns `400 INVALID_TIME_ZONE`.
  - `date` is the server's current UTC instant converted to that zone, applying ADR 0013's server-verified local date. Unlike a Diary entry, clients cannot choose or backdate it: a followup records when it was written.
  - Editing a followup keeps its `date`, `id`, and `createdAt`, and needs no `X-Timezone`. Only `body` and `updatedAt` change.
- **History.** `events` on the detail response is the prayer's dated history, newest written first: `createdAt DESC, id DESC`. Each event's `date` is the writer's local day for display and review; it does not set the order, so a timezone change between two followups cannot reorder them. Every event has a `kind`. This slice writes only `followup`; ROO-246 adds status-change kinds to the same list, so clients must ignore kinds they do not know. Prayer creation is not an event: show the original (`date`, `createdAt`) as the start of the history.
- **One followup at a time.** Editing or deleting a followup affects only that followup. The prayer, its original, and its other events stay. A followup is addressed through its own prayer; using another prayer's id returns `404 PRAYER_FOLLOWUP_NOT_FOUND`.
- **List order is latest activity.** `GET /prayers` orders by `lastActivityAt DESC, createdAt DESC, id DESC`. `lastActivityAt` is the time the latest event was added, or the prayer's `createdAt` when it has none. Editing a followup does not count as new activity; deleting the latest followup moves `lastActivityAt` back.
- **Strict owner isolation and privacy wall.** Every read and write is scoped to the caller's End user (`app.user.id`). Another person's prayer or followup, including a guessed UUID, returns `404`. These tables are never read by Fellowship queries, group analytics, or group exports.
- **Account deletion.** Whole-account deletion (`DELETE /api/v1/users/me`) removes all of the person's prayers and their events via `ON DELETE CASCADE`.

## Routes

### Start a prayer

```
POST /api/v1/journal/prayers
X-Timezone: Asia/Taipei
```

Request body (`extra="forbid"`):

```json
{ "title": "Family peace", "body": "Lord, bring peace to our home." }
```

- `title`: required string, max 200 chars.
- `body`: required string, max 20000 chars.

Response `201` (`PersonalPrayer`):

```json
{
  "id": "0193…",
  "date": "2026-09-08",
  "title": "Family peace",
  "body": "Lord, bring peace to our home.",
  "status": "ongoing",
  "createdAt": "2026-09-08T02:00:00Z",
  "updatedAt": "2026-09-08T02:00:00Z",
  "events": []
}
```

### List the caller's prayers

```
GET /api/v1/journal/prayers?page=0&page_size=20
```

0-based pagination (`page_size` default 20, max 100). Response `200`:

```json
{
  "items": [
    {
      "id": "0193…",
      "date": "2026-09-08",
      "title": "Family peace",
      "body": "Lord, bring peace to our home.",
      "status": "ongoing",
      "createdAt": "2026-09-08T02:00:00Z",
      "updatedAt": "2026-09-08T02:00:00Z",
      "lastActivityAt": "2026-09-10T13:00:00Z",
      "followupCount": 1,
      "latestEvent": {
        "id": "0193…",
        "kind": "followup",
        "date": "2026-09-10",
        "body": "We talked calmly.",
        "createdAt": "2026-09-10T13:00:00Z",
        "updatedAt": "2026-09-10T13:00:00Z"
      }
    }
  ],
  "page": 0,
  "pageSize": 20,
  "total": 1,
  "totalPages": 1
}
```

`latestEvent` is the first item of the detail `events` order, or `null`; its `createdAt` equals `lastActivityAt`. `followupCount` counts text followups only.

### Read one prayer with its history

```
GET /api/v1/journal/prayers/{prayer_id}
```

Returns `200` with `PersonalPrayer` (as above, `events` newest first), or `404 PRAYER_NOT_FOUND`.

### Add a followup

```
POST /api/v1/journal/prayers/{prayer_id}/followups
X-Timezone: Asia/Taipei
```

Request body (`extra="forbid"`): `{ "body": "We talked calmly." }` (required, max 20000 chars).

Response `201` (`PrayerEvent`):

```json
{
  "id": "0193…",
  "kind": "followup",
  "date": "2026-09-10",
  "body": "We talked calmly.",
  "createdAt": "2026-09-10T13:00:00Z",
  "updatedAt": "2026-09-10T13:00:00Z"
}
```

`404 PRAYER_NOT_FOUND` when the prayer does not exist or is not the caller's.

### Edit a followup

```
PATCH /api/v1/journal/prayers/{prayer_id}/followups/{followup_id}
```

Request body (`extra="forbid"`): `{ "body": "We talked calmly again." }`. Returns `200` with the updated `PrayerEvent`, or `404 PRAYER_FOLLOWUP_NOT_FOUND`.

### Delete a followup

```
DELETE /api/v1/journal/prayers/{prayer_id}/followups/{followup_id}
```

Returns `204 No Content`, or `404 PRAYER_FOLLOWUP_NOT_FOUND`. The App confirms before calling it, warning only about this followup.

## Errors

Standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `INVALID_TIME_ZONE` | Missing or invalid IANA `X-Timezone` on create or add followup |
| 400 | `PRAYER_TITLE_REQUIRED` | `title` is empty or whitespace-only after trimming |
| 400 | `PRAYER_BODY_REQUIRED` | `body` is empty or whitespace-only after trimming |
| 400 | `PRAYER_FOLLOWUP_BODY_REQUIRED` | Followup `body` is empty or whitespace-only after trimming |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | `PRAYER_NOT_FOUND` | Prayer does not exist or belongs to another End user (read, add followup) |
| 404 | `PRAYER_FOLLOWUP_NOT_FOUND` | Followup does not exist, is not a followup of that prayer, or belongs to another End user (edit, delete) |
| 422 | — | Invalid JSON shape, missing field, field over max length, or extra fields such as `status` |
| 429 | — | Rate limited |

## Schema and migration notes

- Tables: `journal.personal_prayers` and `journal.personal_prayer_events` (`portal/models/journal/personal_prayer.py`).
- Human migration checklist: [docs/migrations/roo-245-personal-prayers-checklist.md](../migrations/roo-245-personal-prayers-checklist.md).
