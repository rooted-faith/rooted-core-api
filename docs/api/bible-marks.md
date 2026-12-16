# Bible marks: HTTP contract

Contract for the signed-in End user's private **Bookmarks** and **Verse highlights** (ROO-258, parent ROO-257). Persistence notes are in [docs/migrations/roo-258-verse-marks-checklist.md](../migrations/roo-258-verse-marks-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Request bodies and queries are snake_case. Responses are camelCase JSON with no `data` wrapper. Write routes apply `WRITE_RATE_LIMITERS`.

## Rules

- **Address.** A mark belongs to one verse in one Bible version.
  - `youversion_bible_id` is the version's public, immutable identifier ([ADR 0015](../adr/0015-bible-version-preference-by-youversion-id.md)). Do not send the catalog UUID or an abbreviation.
  - `passage_id` is the verse's `passageId` exactly as the chapter read returns it. A verse the publisher merged (12–13) has one address, its first number (`….12`). `….13` is not found.
  - The server checks both against its catalog. A body with any other field, such as an owner, reference label, or verse text, returns `422`.
- **Independent marks.** A verse has at most one bookmark and one highlight per version. Saving or removing one never changes the other, or the same verse in another version.
- **Colors.** `yellow`, `green`, `blue`, `purple`. These are stable tokens; clients choose the shades. One color is active at a time.
- **Added time.** `createdAt` is set by the server when the mark is first added. Repeating a save, recoloring, and undoing a removal all keep it. Saves are safe to retry. Adding a mark again after removing it is a new addition with a new `createdAt`.
- **Strict owner isolation.** The owner always comes from the token. Another person's mark or receipt reads as not found. Marks are never read by Fellowship queries, analytics, or moderation.
- **Never cached.** Successful responses carry `Cache-Control: no-store`. Scripture reads (`/bible/books/{book_id}/chapters/{chapter}`) stay anonymous and never contain marks: read both and combine them in the client.
- **Retired versions.** An inactive version returns `404 VERSION_NOT_FOUND` for chapter reads and saves, like the reader. Its existing marks can still be removed and restored.
- **Account deletion** removes all of the person's marks, removed ones included.

## Removal and Undo

Removing a mark returns a **receipt** for that one removal. Restoring with it brings back the same mark: `id`, version, verse, kind, color, and `createdAt`.

- **The App offers Undo for `undoWindowSeconds` (10)**, counted on its own monotonic clock from when the removal response arrives. It must not restart the count on reload, or store the receipt on the device.
- **The server accepts the receipt for 60 seconds** after it processed the removal. The extra 50 seconds cover the network: the App's 10 s connect and 10 s receive timeouts, for the removal response and again for the restore request. A tap at the last moment is therefore still honored, unless nearly every leg runs to its timeout and the access token also has to be refreshed; the restore then returns `404`. This is not a longer Undo promise: do not show it or rely on it.
- **A receipt works once**, for its owner only. A repeat returns `409 MARK_ALREADY_RESTORED`. If the first restore's response was lost, that `409` means it succeeded: read the chapter again.
- **Any later save or removal of the same mark voids its receipt**, used or not. The later change wins, and the old receipt returns `404`.
- **Showing only the last removal's Undo is the App's job.** Each removal has its own receipt, so a removal on another device does not cancel this one.
- If a removal's response is lost, retrying it returns `404 MARK_NOT_FOUND` and no receipt. The mark is gone, and there is no Undo to offer.

## Routes

### Read a chapter's marks

```
GET /api/v1/bible/marks?youversion_bible_id=1392&book_code=JHN&chapter=3
```

Response `200`, in verse order, bookmark before highlight:

```json
{
  "youversionBibleId": "1392",
  "bookCode": "JHN",
  "chapter": 3,
  "marks": [
    {
      "id": "0193…",
      "kind": "bookmark",
      "youversionBibleId": "1392",
      "passageId": "JHN.3.16",
      "bookCode": "JHN",
      "chapter": 3,
      "verse": 16,
      "color": null,
      "createdAt": "2026-12-15T02:00:00Z"
    },
    {
      "id": "0193…",
      "kind": "highlight",
      "youversionBibleId": "1392",
      "passageId": "JHN.3.16",
      "bookCode": "JHN",
      "chapter": 3,
      "verse": 16,
      "color": "purple",
      "createdAt": "2026-12-15T02:00:05Z"
    }
  ]
}
```

`marks` is empty when the chapter has none, or when the book has no such chapter.

### Save a bookmark

```
PUT /api/v1/bible/bookmarks
```

```json
{ "youversion_bible_id": "1392", "passage_id": "JHN.3.16" }
```

Response `200` with the mark, whether it is new or was already there.

### Save or recolor a highlight

```
PUT /api/v1/bible/highlights
```

```json
{ "youversion_bible_id": "1392", "passage_id": "JHN.3.16", "color": "purple" }
```

Response `200` with the mark.

### Remove a bookmark or a highlight

```
DELETE /api/v1/bible/bookmarks?youversion_bible_id=1392&passage_id=JHN.3.16
DELETE /api/v1/bible/highlights?youversion_bible_id=1392&passage_id=JHN.3.16
```

Response `200`:

```json
{ "receiptId": "7c9e…", "undoWindowSeconds": 10 }
```

### Undo a removal

```
POST /api/v1/bible/marks/restore
```

```json
{ "receipt_id": "7c9e…" }
```

Response `200` with the restored mark.

## Errors

The usual envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 401 | — | Not signed in, or the credential has no End user |
| 404 | `VERSION_NOT_FOUND` | Read or save: unknown or inactive Bible version |
| 404 | `PASSAGE_NOT_FOUND` | Read: the version has no such book. Save: it has no such verse |
| 404 | `MARK_NOT_FOUND` | Remove: the caller has no such active mark |
| 404 | `MARK_RECEIPT_NOT_FOUND` | Restore: the receipt is unknown, expired, someone else's, or voided by a later save or removal of that mark |
| 409 | `MARK_ALREADY_RESTORED` | Restore: this receipt was already used |
| 422 | — | Missing, extra, or malformed field, including an unknown color |
| 429 | — | Rate limited |

## Not in this contract

- Browsing collections across versions, counts, and the latest saved verse (ROO-259).
