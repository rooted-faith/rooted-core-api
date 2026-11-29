# Fellowship publications: HTTP contract

Contract for Posts, Shares, and Announcements with explicit audiences ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-131). The Flutter lists, composers, and homepage summaries (ROO-132) and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-131-fellowship-publications-checklist.md](../migrations/roo-131-fellowship-publications-checklist.md). Group membership, transfer, and archive are in [fellowship-groups.md](fellowship-groups.md); leaving and removal are in [fellowship-departure.md](fellowship-departure.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case. The author is always the caller; no request carries an author, role, or actor.

## Rules

- **Kinds.** `post` (fellowship life and general conversation), `share` (devotional insight or faith response), `announcement` (important information). They share one publication identity; Prayer requests and Gatherings join it later (ROO-133, ROO-135).
- **Audience.** Every publication has an explicit audience, fixed when it is published:
  - `fellowship`: the whole Fellowship, with no Groups.
  - `groups`: one or more distinct Groups of **the same Fellowship**. A Group from another Fellowship is `404 FELLOWSHIP_GROUP_NOT_FOUND`, the same as a Group that does not exist. An archived Group is `409 FELLOWSHIP_GROUP_ARCHIVED`.
- **Owners and Admins read every internal publication**, whatever its audience. Responses say so with `visibleToManagers: true`; a composer should show this notice. A Group audience is not secrecy from Owners and Admins.
- **Who may publish what.**

  | Kind | Owner / Admin | Group Leader | Member |
  | --- | --- | --- | --- |
  | Post, Share | Fellowship, any one Group, or several Groups | Fellowship or own Group | Fellowship or own Group |
  | Announcement | Fellowship, any one Group, or several Groups | Own Group only | No |

  An Unassigned Member publishes Fellowship-wide only. An Owner or Admin who leads a Group keeps their Owner/Admin reach. `GET …/audience-options` returns exactly these choices for the caller.

- **Who reads what.**
  - Owners and Admins: every publication that is not withdrawn, including hidden ones and archived-Group history.
  - The author: their own publications while they remain in the Fellowship, including after a Group transfer, after the Group is archived, and while hidden. This own-content path does not open any other publication of the former Group.
  - Everyone else in the Fellowship: active Fellowship-wide publications, and active publications addressed to the operating Group they belong to now.
  - Leaving or removal ends every path, including the author's own: `403 FELLOWSHIP_NOT_MEMBER`. Rejoining does not bring it back. Authorship belongs to the membership it was written under, so after a rejoin the old publications are read like anyone else's (Fellowship-wide ones only) and can no longer be edited or withdrawn.
  - A publication the caller may not read is `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`, the same as one that does not exist.
- **Editing** changes `title`, `body`, and `lessonDate` only. Only the author edits, and only while the publication is active and they could still publish it to the same audience: not after a transfer out of the Group, a demotion that removes Announcement rights, or an archive. The audience never changes. To reach a wider audience, publish a new publication; existing comments stay with the old one.
- **Withdrawal** is the author's own removal, allowed while they remain a member, even after transfer, archive, or hiding. Nobody reads a withdrawn publication. Withdrawing again succeeds and changes nothing.
- **Hiding** is moderation without rewriting. Owners and Admins hide any publication in their Fellowship. A Group Leader hides only publications addressed solely to the operating Group they lead; Fellowship-wide and multi-Group publications need an Owner or Admin (reporting: ROO-145). Hiding again succeeds and changes nothing. A hidden publication cannot be edited or pinned. There is no un-hide route yet. A Group Leader who hides a publication stops seeing it (only Owners, Admins, and the author read hidden content).
- **Pinning** applies to active Announcements only, by anyone who may publish an Announcement to that audience. Lists show pinned items first (most recently pinned first), then newest first. Withdrawing or hiding unpins.
- **Shares and Daily lessons.** A Share may carry `lesson_date`, the calendar date of the Daily lesson it responds to ([ADR 0010](../adr/0010-calendar-daily-lesson-remove-series-and-plans.md)). Other kinds refuse it. The server stores the date only; it never copies Lesson note text, journals, or personal prayers. A Share is always written explicitly by its author.
- **Archive.** An archived Group accepts no new publications, edits, or pins. Its history stays with it and is never copied to replacement Groups.
- **Concurrency.** Publish, edit, withdraw, hide, and pin lock the Fellowship row first, the same lock Group transfer and archive take. A publication cannot land in a Group that is being archived, and an author being transferred cannot edit in between.

## Shapes

**Publication**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "kind": "share",
  "title": "Psalm 23",
  "body": "The Lord is my shepherd…",
  "lessonDate": "2026-11-28",
  "audience": {
    "scope": "groups",
    "groups": [{"id": "0193…", "name": "Young adults", "status": "active"}],
    "visibleToManagers": true
  },
  "author": {"userId": "0193…", "displayName": "Lydia"},
  "status": "active",
  "isPinned": false,
  "pinnedAt": null,
  "createdAt": "2026-11-28T12:00:00Z",
  "editedAt": null,
  "viewer": {"canEdit": true, "canWithdraw": true, "canHide": false, "canPin": false}
}
```

- `audience.groups` is empty for `scope: "fellowship"`. Group `status` is `active` or `archived`.
- `status` is `active` or `hidden`. Only Owners, Admins, and the author ever receive `hidden`.
- `author` is `null` once the author's account is deleted (retained Announcements, ROO-148). `displayName` may be `null`.
- `viewer` comes from the same rules the server enforces. Use it to show or hide actions; the server still checks every request.

**Publication page** (the shared pagination shape; `page` starts at 0):

```json
{"items": [/* Publication */], "page": 0, "pageSize": 20, "total": 3, "totalPages": 1}
```

**Audience options**:

```json
{
  "kind": "announcement",
  "canPublish": true,
  "fellowshipWide": false,
  "groups": [{"id": "0193…", "name": "Young adults"}],
  "multipleGroups": false,
  "visibleToManagers": true
}
```

`groups` lists the operating Groups the caller may target. `multipleGroups` says whether several of them may be chosen together (Owners and Admins only).

## Routes

All under `/api/v1/fellowships/{fellowship_id}`.

### List publications

`GET /publications?kind=&pinned=&page=0&page_size=20` → Publication page.

- `kind`: `post`, `share`, or `announcement`. Omit for every kind.
- `pinned`: `true` for pinned Announcements only, `false` for unpinned only.
- `page_size`: 1–100.

Filters only narrow what the caller may read.

### Audience options

`GET /publications/audience-options?kind=post` → Audience options.

### Publish

`POST /publications` → `201` Publication.

```json
{
  "kind": "post",
  "title": "Saturday picnic",
  "body": "Bring a friend.",
  "lesson_date": null,
  "audience": {"scope": "groups", "group_ids": ["0193…"]}
}
```

`title` is optional (up to 120 characters; blank becomes `null`). `body` is 1–5000 characters and may not be blank. `lesson_date` is for Shares only.

### Get a publication

`GET /publications/{publication_id}` → Publication.

### Edit

`PUT /publications/{publication_id}` → Publication.

```json
{"title": "Saturday picnic", "body": "Bring a friend and a chair.", "lesson_date": null}
```

The body replaces all three fields. Unknown fields are refused (`422`), including `audience`.

### Withdraw

`POST /publications/{publication_id}/withdraw` → `204`.

### Hide

`POST /publications/{publication_id}/hide` → `204`.

### Pin and unpin

`PUT /publications/{publication_id}/pin` → Publication. `DELETE /publications/{publication_id}/pin` → Publication. Both are idempotent.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_PUBLICATION_KIND` | `kind` is not `post`, `share`, or `announcement` (publish, list filter, audience options) |
| 400 | `FELLOWSHIP_INVALID_AUDIENCE` | Unknown scope; `fellowship` with Groups; `groups` with none or with duplicates |
| 400 | `FELLOWSHIP_LESSON_DATE_NOT_ALLOWED` | `lesson_date` on a Post or Announcement |
| 400 | `FELLOWSHIP_PUBLICATION_NOT_PINNABLE` | Pinning anything but an Announcement |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | The audience is not available to the caller for this kind; editing or withdrawing someone else's publication; editing after losing the right to publish there; hiding or pinning outside the caller's scope |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists (mutations) |
| 404 | `FELLOWSHIP_GROUP_NOT_FOUND` | An audience Group does not exist in this Fellowship |
| 404 | `FELLOWSHIP_PUBLICATION_NOT_FOUND` | No such publication, withdrawn, or not readable by the caller |
| 409 | `FELLOWSHIP_GROUP_ARCHIVED` | Publishing to, or editing or pinning a publication addressed to, an archived Group |
| 409 | `FELLOWSHIP_PUBLICATION_HIDDEN` | Editing or pinning a hidden publication |
| 422 | — | Request validation (lengths, unknown edit fields) |

## Not in this contract

- Comments, Encouragements, and Prayer requests (ROO-133); Gatherings (ROO-135).
- Public publication and anonymous reduced reads (ROO-139). Every publication here is internal.
- Reports, the platform moderation queue, and un-hiding (ROO-145).
- Notifications for new Announcements (ROO-143, ROO-150). Posts and Shares never push.
- Account deletion and the "此帳號已刪除" author label (ROO-148).
