# Journal timeline: HTTP contract

Read contract for the signed-in End user's mixed Journal timeline (**日誌**; ROO-242, parent ROO-238). It combines two sources only: **Diary entries** (日記, [journal-diaries.md](journal-diaries.md)) and **Daily devotion responses** (每日靈修, [devotion-daily-response.md](devotion-daily-response.md)). Design decisions live in [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md).

All timeline routes are read-only and require a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. This contract describes the code in this repository; it does not claim a live deployment, which [ROO-252](https://linear.app/jayhsia/issue/ROO-252) verifies.

## Rules

- **Canonical sources, no copies.** Diary items are read from `journal.diaries`. Daily devotion response items are read from `devotion.lesson_notes`, the same rows Today writes and reads (`PUT /api/v1/devotion/notes`, `GET /api/v1/devotion/notes/{date}`). A response keeps the same `id` in Today and in Journal. Journal never creates, backfills, edits, or deletes a response; diary writes stay on `/api/v1/journal/diaries`.
- **Stable identity.** An item is identified by `(source, id)`. `source` is `diary` or `devotion`.
- **Record date, not edit date.** `date` is the record's calendar date: the diary's chosen date, or the response's lesson date. It is a plain `YYYY-MM-DD` date with no time zone conversion, so no `X-Timezone` header is needed for these reads. Editing a record changes `updatedAt` only; it never moves the record to the edit day. Changing a diary's `date` moves it to the new date.
- **Ordering.** `date DESC, createdAt DESC, id DESC`: the latest record day first, then newest creation within that day. `createdAt` and `updatedAt` are UTC instants.
- **Pagination.** 0-based `page` (default `0`) and `page_size` (default `20`, max `100`). The response has `items`, `page`, `pageSize`, `total`, `totalPages`. The order is total (it ends with `id`), so walking the pages of an unchanged timeline returns every record exactly once. If records are added or deleted while paging, offsets can shift: refetch from page `0` after a write.
- **Filters combine with AND.** `source`, `date`, and `q` can be used together. Leaving a filter out (or sending a blank `q`) removes it.
- **Text search (`q`).** Case-insensitive substring match; `%` and `_` are matched literally. It searches:
  - diary: `title`, `body`;
  - devotion response: each reflection answer in `reflects`, free notes `body`, and the lesson's passage reference `passage.ref` in the request locale.
  Daily lessons have no authored title, so response items have `title: null`; clients show the passage reference as the heading.
- **Calendar markers.** `GET /timeline/dates` lists the dates in a range that have at least one of the caller's records. It only finds records: selecting a date in a client filters the timeline with `date`, and never creates or backfills a response.
- **Passage context (devotion items).** `passage` is the Daily lesson currently scheduled on the response's date (ready lessons only), or `null` when no lesson is scheduled there. `passage.start` / `passage.end` are passage ids such as `JHN.3.16`. `passage.ref` is built from the lesson's passage address in the `Book C:V–C:V` shape Today uses, with the book name from the request locale's Bible (`Accept-Language`, resolved like Today). Today builds its `ref` from the verses it loads, so the two can differ for merged verse ranges; the timeline never loads verses. `ref` is `null` when that Bible has no such book or the passage spans two books, and text search on the passage reference only matches the request locale's book names. `reflectPrompts` are the lesson's reflection prompts in the request locale, or `null` if no lesson or no translation exists for that locale. `reflects` and `reflectPrompts` are both in the current question order ([ADR 0019](../adr/0019-normalize-reflection-questions-translations-and-answers.md)). Neither field depends on, or changes, the stored response.
- **Owner isolation and privacy wall.** Every route reads only the caller's own End user (`app.user.id`). Another user's record, or a record requested under the wrong `source`, returns `404 TIMELINE_RECORD_NOT_FOUND`. Timeline content is never used by Fellowship queries, group analytics, or exports.
- **Deletion.** Deleted diaries disappear from the timeline and calendar immediately. Responses cannot be deleted individually. Whole-account deletion (`DELETE /api/v1/users/me`) removes both sources through `ON DELETE CASCADE`; the timeline stores nothing of its own.

## Routes

### List the timeline

```
GET /api/v1/journal/timeline?page=0&page_size=20&source=diary&date=2026-09-08&q=listen
```

| Query | Type | Notes |
| --- | --- | --- |
| `page` | int ≥ 0 | default `0` |
| `page_size` | int 1–100 | default `20` |
| `source` | `diary` \| `devotion` | optional; omit for both |
| `date` | `YYYY-MM-DD` | optional; one record date |
| `q` | string ≤ 200 chars | optional; trimmed, blank means no text filter |

Response `200`:

```json
{
  "items": [
    {
      "source": "diary",
      "id": "0193…",
      "date": "2026-09-08",
      "title": "Listen",
      "body": "Learning to listen.",
      "reflects": null,
      "reflectPrompts": null,
      "passage": null,
      "createdAt": "2026-09-08T13:00:00Z",
      "updatedAt": "2026-09-08T13:00:00Z"
    },
    {
      "source": "devotion",
      "id": "0193…",
      "date": "2026-09-08",
      "title": null,
      "body": "Optional free notes.",
      "reflects": ["I will listen", "Call my sister"],
      "reflectPrompts": ["What is God saying to you?", "How will you respond?"],
      "passage": { "start": "JHN.3.16", "end": "JHN.3.18", "ref": "約翰福音 3:16–3:18" },
      "createdAt": "2026-09-08T10:00:00Z",
      "updatedAt": "2026-09-08T10:05:00Z"
    }
  ],
  "page": 0,
  "pageSize": 20,
  "total": 2,
  "totalPages": 1
}
```

Item fields:

| Field | Diary | Devotion response |
| --- | --- | --- |
| `title` | string | always `null` |
| `body` | string | free notes, `string \| null` |
| `reflects` | `null` | reflection answers, list of strings |
| `reflectPrompts` | `null` | lesson prompts in the request locale, or `null` |
| `passage` | `null` | `{start, end, ref}` or `null` |

### Calendar markers

```
GET /api/v1/journal/timeline/dates?from=2026-09-01&to=2026-09-30&source=devotion
```

- `from`, `to`: required inclusive `YYYY-MM-DD` dates; `from <= to`, at most 366 days.
- `source`: optional `diary` | `devotion`.

Response `200` (dates ascending, each listed once):

```json
{
  "from": "2026-09-01",
  "to": "2026-09-30",
  "dates": ["2026-09-03", "2026-09-08"]
}
```

### Read one timeline record

```
GET /api/v1/journal/timeline/{source}/{record_id}
```

Returns `200` with one item in the shape above, or `404 TIMELINE_RECORD_NOT_FOUND`. Use this for Journal detail of a daily devotion response; diary detail may use either this route or `GET /api/v1/journal/diaries/{diary_id}`.

## Errors

Standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `TIMELINE_DATE_RANGE_INVALID` | `from` is after `to`, or the range covers more than 366 days |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | `TIMELINE_RECORD_NOT_FOUND` | No record with that `source` and `id` for the caller (including other users' records) |
| 422 | — | Unknown `source`, invalid date, `q` over 200 characters, `page`/`page_size` out of range, or missing `from`/`to` |

## Schema and migration notes

**No schema change or Alembic migration is required for ROO-242.** The timeline reads existing tables: `journal.diaries` (index `ix_diaries_user_date_created`) and `devotion.lesson_notes` (unique `(user_id, date)`), joined to the Daily lesson schedule, Devotion translations, and Bible books for passage context. Text search scans only the caller's own rows, so no search index is added.
