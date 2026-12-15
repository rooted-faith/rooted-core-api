# Private Diary: HTTP contract

Contract for the signed-in End user's independent private diary entries (**日記**; ROO-241, parent ROO-238). Design decisions live in [ADR 0013](../adr/0013-verify-write-local-date-from-timezone-header.md) and [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md).

All diary routes require a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Write routes apply `WRITE_RATE_LIMITERS`.

## Rules

- **Independent writing, no category chooser.** A diary entry is created from Journal with an explicit `title`, `body`, and calendar `date`. It is not a response to a Daily lesson and has no reflection/confession category field.
- **Required non-whitespace title and body.** Leading and trailing whitespace is trimmed from `title` and `body`. Empty or whitespace-only values are rejected (`400 DIARY_TITLE_REQUIRED` / `400 DIARY_BODY_REQUIRED`); a missing or blank title is never derived from the first line of `body`.
- **Local-date contract (today or earlier, never future).**
  - `POST /api/v1/journal/diaries` requires `X-Timezone` containing a valid IANA time zone name (for example `America/Toronto` or `Asia/Taipei`). Missing or invalid `X-Timezone` returns `400 INVALID_TIME_ZONE`.
  - When `date` is omitted or `null` on create, it defaults to the server's current UTC instant converted to `X-Timezone`.
  - Past dates and today (`date <= current_local_date`) are accepted; future dates (`date > current_local_date`) return `400 DIARY_DATE_IN_FUTURE`.
  - On `PATCH /api/v1/journal/diaries/{diary_id}`, `X-Timezone` is required whenever `date` is included in the payload, and future dates are rejected with `400 DIARY_DATE_IN_FUTURE`.
- **Record date is separate from timestamps.** Editing an older diary entry updates `updatedAt` while keeping its `id`, `createdAt`, and `date` (unless `date` is explicitly changed).
- **Mixed timeline.** Diary entries also appear with Daily devotion responses in the Journal timeline: see [journal-timeline.md](journal-timeline.md).
- **Ordering and pagination.** `GET /api/v1/journal/diaries` uses 0-based pagination (`page=0`, `page_size=20`, max `100`) ordered by `date DESC, created_at DESC, id DESC` so the latest record day appears first and creation order breaks ties within the same day.
- **Strict owner isolation and privacy wall.** Every list, detail, edit, and delete operation is scoped to the authenticated caller's End user (`app.user.id`). Reading, editing, or deleting another user's diary (including by guessed UUID) returns `404 DIARY_NOT_FOUND`. `journal.diaries` is never exposed in Fellowship queries, group analytics, or group exports.
- **Deletion and account deletion.** `DELETE /api/v1/journal/diaries/{diary_id}` permanently deletes the caller's entry (`204 No Content`). Whole-account deletion (`DELETE /api/v1/users/me`) removes all rows in `journal.diaries` via `ON DELETE CASCADE`.

## Routes

### Create a diary entry

```
POST /api/v1/journal/diaries
X-Timezone: America/Toronto
```

Request body (`extra="forbid"`):

```json
{
  "title": "Quiet morning",
  "body": "Grateful for peace today.",
  "date": "2026-09-08"
}
```

- `title`: required string, max 200 chars, non-whitespace after trimming.
- `body`: required string, max 20000 chars, non-whitespace after trimming.
- `date`: optional ISO calendar date (`YYYY-MM-DD`); defaults to caller's current local date in `X-Timezone`.

Response `201`:

```json
{
  "id": "0193…",
  "date": "2026-09-08",
  "title": "Quiet morning",
  "body": "Grateful for peace today.",
  "createdAt": "2026-09-09T02:00:00Z",
  "updatedAt": "2026-09-09T02:00:00Z"
}
```

### List the caller's diary entries

```
GET /api/v1/journal/diaries?page=0&page_size=20
```

Response `200`:

```json
{
  "items": [
    {
      "id": "0193…",
      "date": "2026-09-08",
      "title": "Quiet morning",
      "body": "Grateful for peace today.",
      "createdAt": "2026-09-09T02:00:00Z",
      "updatedAt": "2026-09-09T02:00:00Z"
    }
  ],
  "page": 0,
  "pageSize": 20,
  "total": 1,
  "totalPages": 1
}
```

### Read one diary entry

```
GET /api/v1/journal/diaries/{diary_id}
```

Returns `200` with `DiaryResponse`, or `404 DIARY_NOT_FOUND` if the entry does not exist or belongs to another End user.

### Edit a diary entry

```
PATCH /api/v1/journal/diaries/{diary_id}
X-Timezone: America/Toronto   # required when `date` is provided
```

Request body (`extra="forbid"`, at least one of `title`, `body`, `date` must be provided):

```json
{
  "title": "Quiet morning (revised)",
  "body": "Updated reflection.",
  "date": "2026-09-07"
}
```

- Sending `{"date": null}` is rejected with `422`.
- Returns `200` with the updated `DiaryResponse`, preserving `id` and `createdAt`.

### Delete a diary entry

```
DELETE /api/v1/journal/diaries/{diary_id}
```

Returns `204 No Content`, or `404 DIARY_NOT_FOUND` if the entry does not exist or belongs to another End user.

## Errors

Standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `INVALID_TIME_ZONE` | Missing or invalid IANA `X-Timezone` header on create, or on edit when `date` is provided |
| 400 | `DIARY_TITLE_REQUIRED` | `title` is empty or whitespace-only after trimming (or explicitly `null` on edit) |
| 400 | `DIARY_BODY_REQUIRED` | `body` is empty or whitespace-only after trimming (or explicitly `null` on edit) |
| 400 | `DIARY_DATE_IN_FUTURE` | `date` is later than the caller's current local date in `X-Timezone` |
| 400 | `DIARY_UPDATE_EMPTY` | `PATCH` body provides none of `title`, `body`, `date` |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | `DIARY_NOT_FOUND` | Diary does not exist or belongs to another End user |
| 422 | — | Invalid JSON shape, field exceeds max length, `date: null` on `PATCH`, or forbidden extra fields |
| 429 | — | Rate limited |

## Schema and migration notes

- Schema & table: `journal.diaries` (`portal/models/journal/diary.py`).
- Human migration checklist: [docs/migrations/roo-241-journal-diaries-checklist.md](../migrations/roo-241-journal-diaries-checklist.md).
