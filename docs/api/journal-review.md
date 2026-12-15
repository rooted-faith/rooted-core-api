# Journey review: HTTP contract

Read contract for the signed-in End user's **Journey review** (歷程回顧; ROO-248, parent ROO-238): one week's or one month's existing records in three sections, **Diary entries** (日記, [journal-diaries.md](journal-diaries.md)), **Daily devotion responses** (每日靈修, [devotion-daily-response.md](devotion-daily-response.md)), and prayer progress (禱告進展) from **Personal prayers** ([journal-prayers.md](journal-prayers.md)). Design decisions live in [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md).

The route is read-only and requires a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. This contract describes the code in this repository; it does not claim a live deployment, which [ROO-252](https://linear.app/jayhsia/issue/ROO-252) verifies.

## Route

```
GET /api/v1/journal/review?period=week&date=2026-12-15
```

| Query | Type | Notes |
| --- | --- | --- |
| `date` | `YYYY-MM-DD` | required; any date inside the wanted period |
| `period` | `week` \| `month` | default `week` |

Response `200`:

```json
{
  "period": "week",
  "from": "2026-12-13",
  "to": "2026-12-19",
  "diaries": [
    {
      "source": "diary",
      "id": "0193…",
      "date": "2026-12-14",
      "title": "Listen",
      "body": "Learning to listen.",
      "reflects": null,
      "reflectPrompts": null,
      "passage": null,
      "createdAt": "2026-12-14T13:00:00Z",
      "updatedAt": "2026-12-14T13:00:00Z"
    }
  ],
  "devotionResponses": [
    {
      "source": "devotion",
      "id": "0193…",
      "date": "2026-12-14",
      "title": null,
      "body": "Optional free notes.",
      "reflects": ["I will listen", "Call my sister"],
      "reflectPrompts": ["What is God saying to you?", "How will you respond?"],
      "passage": { "start": "JHN.3.16", "end": "JHN.3.18", "ref": "約翰福音 3:16–3:18" },
      "createdAt": "2026-12-14T10:00:00Z",
      "updatedAt": "2026-12-14T10:05:00Z"
    }
  ],
  "prayerProgress": [
    {
      "kind": "status_change",
      "id": "0193…",
      "date": "2026-12-15",
      "prayerId": "0193…",
      "prayerTitle": "Family peace",
      "body": "We made peace.",
      "fromStatus": "ongoing",
      "toStatus": "answered",
      "createdAt": "2026-12-15T13:00:00Z",
      "updatedAt": "2026-12-15T13:00:00Z"
    }
  ]
}
```

## Period and dates

- **The client sends its local date.** As with other date reads ([ADR 0013](../adr/0013-verify-write-local-date-from-timezone-header.md)), the server does not work out "today" and needs no `X-Timezone`. Send the reader's current local date for the current period.
- **The server chooses the boundaries** and returns them as inclusive `from` and `to`. A week is the seven days containing `date`, starting on the caller's saved `weekStart` preference (`sunday` or `monday`, `GET /api/v1/users/me`). A month is the calendar month containing `date`.
- **Other periods.** For the previous period, send the day before `from`. There is no limit on how far back. A period with no records, including a future one, returns `200` with empty sections; not offering future periods is the client's choice.
- **After a `weekStart` change** the same `date` can return a different week. Refetch, and label the period from `from` and `to` rather than computing it in the client.
- Dates are plain calendar dates saved with each record. They are not converted to the reader's current time zone.

## Sections

All three keys are always present. An empty section is `[]`.

- **`diaries` and `devotionResponses`** use the item shape of [journal-timeline.md](journal-timeline.md), with the same `id` and full text. Membership is the record `date`: the diary's chosen date or the response's lesson date, never the day it was written or edited. Order is `date DESC, createdAt DESC, id DESC`. `passage` and `reflectPrompts` follow the timeline's locale rules.
- **`prayerProgress`** has one item per thing that happened to a prayer in the period. Membership is the item's own `date`, so a followup this week appears even if its prayer began last year.

| `kind` | `id` | `date` | `body` | `fromStatus`, `toStatus` |
| --- | --- | --- | --- | --- |
| `created` | the prayer's id (same as `prayerId`) | day the prayer was started | original prayer | `null` |
| `followup` | the event's id | day it was written | followup text | `null` |
| `status_change` | the event's id | day it was changed | optional explanation, may be `null` | set |

- Every item has `prayerId` and `prayerTitle`. Identify an item by `(kind, id)`.
- Order is `createdAt DESC, id DESC`, the write order used by the prayer's own history. A time zone change between two items can therefore put a later `date` below an earlier one.
- `updatedAt` on `created` equals `createdAt`, because the original is never edited.
- Progress of archived prayers is included. `archive` and `restore` events are never included; they stay in `GET /api/v1/journal/prayers/{prayer_id}`.
- Clients must ignore kinds they do not know.

## Completeness

**The response is complete and is not paginated.** Each section holds every matching record in `from`–`to`, with full text. There is no item cap, no truncation, and no "has more" flag, so a section's length is its count. The period is at most 31 days.

## Source data, privacy, and deletion

- A review is a view. Each request reads the current `journal.diaries`, `devotion.lesson_notes`, `journal.personal_prayers`, and `journal.personal_prayer_events` rows; nothing is stored. Edits, date changes, and deletions show on the next read.
- Only the caller's own records are read. The route takes no user or record id, so there is no way to ask for another person's review.
- Review content is never used by Fellowship queries, group analytics, or exports. Whole-account deletion removes all the sources.
- There is no AI interpretation, required reflection, or score.

## Errors

Standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | — | The End user has no Preferences row, for either `period` (same as `GET /api/v1/users/me`; provisioning always creates one) |
| 422 | — | Missing or invalid `date`, or unknown `period` |

## Schema and migration notes

**No schema change or Alembic migration is required for ROO-248.** It reads existing tables through existing indexes: diaries and responses by `(user_id, date)`, prayers by `user_id`, and events by `prayer_id`.
