# Daily devotion response: HTTP contract

Contract for the signed-in End user's single private saved response to a Daily lesson date (**每日靈修**; ROO-240, parent ROO-238). Design decisions live in [ADR 0013](../adr/0013-verify-write-local-date-from-timezone-header.md) and [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md).

All daily-response routes require a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper.

## Rules

- **Required reflection answers, optional free notes.** Today's writing flow stays unchanged: every reflection prompt for that day must be answered (`reflects`, non-empty list where every answer is non-blank after trimming, matching the scheduled lesson's prompt count when a lesson is scheduled for that date), while free notes (`body`) are optional (`null` or omitted, and whitespace-only `body` is normalized to `null`). Clients must validate required `reflects` locally before calling the API; the server enforces the same rule independently (`400 LESSON_NOTE_REFLECTS_INCOMPLETE`).
- **One canonical record per End user and date.** Writing is bound to `(user_id, date)`, not to a pooled `devotions` content row. Repeated saves on the same day update `body`, `reflect_answers`, and `updatedAt` in place while keeping the same `id` and `createdAt`. Today (`GET /api/v1/devotion/today`, `GET /api/v1/devotion/lessons/{date}`), direct response reads (`GET /api/v1/devotion/notes/{date}`), Journal detail (rendered similarly to Today's saved devotion result), and Journey review all read this same canonical record.
- **Current local date only for writes.** `PUT /api/v1/devotion/notes` requires `X-Timezone` containing a valid IANA time zone name (for example `America/Toronto` or `Asia/Taipei`). The server converts its current UTC instant into `X-Timezone` and accepts the write only when `date` equals that local calendar date. Missing or invalid `X-Timezone` returns `400 INVALID_TIME_ZONE`. Past dates, future dates, and saves that cross midnight return `400 LESSON_NOTE_DATE_NOT_TODAY` without mutating stored data.
- **Historical responses are read-only; no individual deletion.** Past responses remain readable via `GET /api/v1/devotion/notes/{date}` and `GET /api/v1/devotion/lessons/{date}`. No `DELETE` route is exposed for daily responses (including today's): `DELETE /api/v1/devotion/notes` and `DELETE /api/v1/devotion/notes/{date}` return `405 Method Not Allowed`. Because all reflection answers are required on every save, blank replacement cannot act as an undocumented deletion path. Whole-account deletion (`DELETE /api/v1/users/me`) removes all rows in `devotion.lesson_notes` via `ON DELETE CASCADE`.
- **Independent of Encounter day.** Writing a daily response is optional and never gates `POST /api/v1/devotion/encounters`. Saving a response does not record an Encounter day.
- **Private to the author.** Every read and write is scoped to the authenticated caller's End user. `devotion.lesson_notes` is never exposed in Fellowship queries, group analytics, or exports.

## Routes

### Save or replace today's daily devotion response

```
PUT /api/v1/devotion/notes
X-Timezone: America/Toronto
```

Request body:

```json
{
  "date": "2026-09-09",
  "body": "Optional free notes.",
  "reflects": [
    "Answer to reflection prompt 1",
    "Answer to reflection prompt 2"
  ]
}
```

- `reflects`: required list of non-blank strings. Leading and trailing whitespace is trimmed from each answer. When a Daily lesson is scheduled on `date` with `N` reflection prompts (`N > 0`), `reflects` must contain exactly `N` non-blank answers.
- `body`: optional (`string | null`). Leading and trailing whitespace is trimmed; empty or whitespace-only values are normalized to `null`.
- Unknown extra fields are forbidden (`422`).

Response `200`:

```json
{
  "id": "0193…",
  "date": "2026-09-09",
  "body": "Optional free notes.",
  "reflects": [
    "Answer to reflection prompt 1",
    "Answer to reflection prompt 2"
  ],
  "createdAt": "2026-09-09T14:20:00Z",
  "updatedAt": "2026-09-09T14:25:00Z"
}
```

### Read the caller's daily devotion response by date

```
GET /api/v1/devotion/notes/{date}
```

- `date` is an ISO calendar date (`YYYY-MM-DD`).
- Works for today and historical dates, even if no Daily lesson is scheduled on that date.
- Returns `200` with the same `LessonNoteResponse` shape (`id`, `date`, `body`, `reflects`, `createdAt`, `updatedAt`), or `404 LESSON_NOTE_NOT_FOUND` if the caller has no response for that date.

### Embedded response on Daily lesson reads

`GET /api/v1/devotion/today?date=YYYY-MM-DD` and `GET /api/v1/devotion/lessons/{date}` return:

- For signed-in callers: `note` is either the caller's `LessonNoteResponse` (`id`, `date`, `body`, `reflects`, `createdAt`, `updatedAt`) or `null`.
- For anonymous callers: `note` is omitted and `"note"` appears in `locked`.

## Errors

The standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `INVALID_TIME_ZONE` | Missing or invalid IANA `X-Timezone` header on `PUT /api/v1/devotion/notes` |
| 400 | `LESSON_NOTE_DATE_NOT_TODAY` | Request `date` does not equal the server's current date in `X-Timezone` (past, future, or after midnight) |
| 400 | `LESSON_NOTE_REFLECTS_INCOMPLETE` | `reflects` is empty, contains any null/blank answer, or does not match the scheduled Daily lesson's reflection prompt count |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | `LESSON_NOTE_NOT_FOUND` | Caller has no saved response for `{date}` on `GET /api/v1/devotion/notes/{date}` |
| 405 | — | Unsupported method such as `DELETE /api/v1/devotion/notes` or `DELETE /api/v1/devotion/notes/{date}` |
| 422 | — | Invalid JSON shape, missing `date`, or forbidden extra fields |

## Schema and migration notes

- Table: `devotion.lesson_notes` (`portal/models/devotion/devotion.py`, created by migration `b9d987b805f3`).
- **No schema change or Alembic migration is required for ROO-240**: the existing table already provides `id`, `user_id` (`ON DELETE CASCADE`), `date`, `UniqueConstraint("user_id", "date")`, `body` (`nullable=True` for optional notes), `reflect_answers` (`JSONB NOT NULL`), `created_at`, and `updated_at`.
