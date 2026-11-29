# Fellowship publications: HTTP contract

Contract for Posts, Shares, Announcements, and Prayer requests with explicit audiences, and for prayer and comments on them ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-131, ROO-133). The Flutter lists, composers, and homepage summaries (ROO-132), the Prayer wall and comment journeys (ROO-134), and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-131-fellowship-publications-checklist.md](../migrations/roo-131-fellowship-publications-checklist.md) and [docs/migrations/roo-133-fellowship-prayer-comments-checklist.md](../migrations/roo-133-fellowship-prayer-comments-checklist.md). Group membership, transfer, and archive are in [fellowship-groups.md](fellowship-groups.md); leaving and removal are in [fellowship-departure.md](fellowship-departure.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case. The author is always the caller; no request carries an author, role, or actor.

## Rules

- **Kinds.** `post` (fellowship life and general conversation), `share` (devotional insight or faith response), `announcement` (important information), `prayer` (a Prayer request). They share one publication identity, audience model, and comment contract. Gatherings join it later (ROO-135) and reuse the same comment routes.
- **Audience.** Every publication has an explicit audience, fixed when it is published:
  - `fellowship`: the whole Fellowship, with no Groups.
  - `groups`: one or more distinct Groups of **the same Fellowship**. A Group from another Fellowship is `404 FELLOWSHIP_GROUP_NOT_FOUND`, the same as a Group that does not exist. An archived Group is `409 FELLOWSHIP_GROUP_ARCHIVED`.
- **Owners and Admins read every internal publication**, whatever its audience. Responses say so with `visibleToManagers: true`; a composer should show this notice. A Group audience is not secrecy from Owners and Admins.
- **Who may publish what.**

  | Kind | Owner / Admin | Group Leader | Member |
  | --- | --- | --- | --- |
  | Post, Share, Prayer request | Fellowship, any one Group, or several Groups | Fellowship or own Group | Fellowship or own Group |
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
- **Archive.** An archived Group accepts no new publications, edits, pins, comments, prayer, or outcome changes. A publication with **any** archived audience Group counts as archived for these, even if its other Groups still operate. Its history (text, comments, prayer count) stays with it and is never copied to replacement Groups.
- **Public reading.** Nothing here is public yet (ROO-139). The rule is already fixed in the domain (`may_publish_publicly`): only Owners and Admins, only a Fellowship-wide audience, and only Posts and Announcements (Gatherings later). **Prayer requests and Shares are never public.** Today any `scope` other than `fellowship` or `groups`, including `public`, is `400 FELLOWSHIP_INVALID_AUDIENCE`.
- **Concurrency.** Publish, edit, withdraw, hide, pin, pray, outcome changes, and comment add/withdraw lock the Fellowship row first, the same lock Group transfer and archive take. Nothing can land in a Group that is being archived, and an author being transferred cannot edit in between.

### Prayer requests

- **Outcome** is separate from `status`. A new Prayer request is `ongoing`. Its author may mark it `answered`, with an optional `answerNote`, and may set it back to `ongoing` (which clears the note and `answeredAt`). Marking it answered again keeps the first `answeredAt` and replaces the note. An answered request stays readable to the same audience.
- **Withdrawal is not an answer.** Withdrawing uses the normal withdraw route and removes the request for everyone. It never sets `answered`.
- **Who sets the outcome:** the author only, under the same rule as editing: the request is active, and the author could still publish it to the same audience. Not after a transfer out of the Group, not while hidden, not in an archive.
- **Prayer (代禱).** `PUT …/prayed` records that the caller prayed. It counts **each End user once per request**, enforced by a unique key in the database: repeated taps, retries, and concurrent duplicates all leave one row. Repeating it returns `200` with the same count. There is no "un-pray". Leaving the Fellowship does not remove a past prayer from the count; a rejoined person who already prayed still counts once.
- **Who may pray:** anyone who may comment (below), only on an `ongoing` request. An answered request refuses new prayer (`409 FELLOWSHIP_PRAYER_ANSWERED`); someone who already prayed still gets `200`.
- **Identities.** Responses carry only `prayerCount` and the caller's own `hasPrayed`. No route lists who prayed.

### Comments and Encouragements

- One comment contract for every kind. A comment on a Prayer request is what the App calls an **Encouragement**. Comments are flat (no replies) and up to 1000 characters.
- **Reading a thread** follows the publication's audience, not the author's own-content path:
  - Owners and Admins: every thread of a publication that is not withdrawn, including hidden ones and archived-Group history.
  - Everyone else: threads of **active** publications in their current audience (Fellowship-wide, or a Group they are in now that still operates).
  - The author's own-content path (after a transfer out of the Group, or while their publication is hidden) shows the publication but **not** its responses: `commentCount` and `prayer.prayerCount` are `null`, and the comment and prayer routes answer `403 FELLOWSHIP_PERMISSION_DENIED`. The outcome stays visible.
- **Commenting** needs thread access plus an active publication whose audience Groups all still operate.
- **Withdrawing a comment** is the comment author's own removal, under the membership they wrote it with. It works even where they can no longer read the thread (transfer, archive, hiding), so nobody is stuck with their words. Nobody reads a withdrawn comment. Repeating it succeeds. Managers cannot withdraw other people's comments (moderation: ROO-145).
- **Audiences never widen.** Comments belong to one publication. Publishing a wider audience means a new publication with an empty thread.
- **Leaving** ends every path, own comments included (`403 FELLOWSHIP_NOT_MEMBER`). After rejoining, old comments are no longer the person's own.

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
  "prayer": null,
  "commentCount": 0,
  "viewer": {"canEdit": true, "canWithdraw": true, "canHide": false, "canPin": false, "canComment": true, "canPray": false, "hasPrayed": false, "canUpdatePrayerOutcome": false}
}
```

- `audience.groups` is empty for `scope: "fellowship"`. Group `status` is `active` or `archived`.
- `status` is `active` or `hidden`. Only Owners, Admins, and the author ever receive `hidden`.
- `author` is `null` once the author's account is deleted (retained Announcements, ROO-148). `displayName` may be `null`.
- `prayer` is `null` for every kind but `prayer`.
- `commentCount` counts comments not withdrawn. It and `prayer.prayerCount` are `null` when the caller reads the publication only through the own-content path (see Comments).
- `viewer` comes from the same rules the server enforces. Use it to show or hide actions; the server still checks every request. `canPray` is `false` once `hasPrayed` is `true`.

A Prayer request:

```json
{
  "kind": "prayer",
  "title": "Surgery",
  "body": "Please pray for my mother.",
  "prayer": {"outcome": "answered", "answeredAt": "2026-11-30T09:00:00Z", "answerNote": "She is home.", "prayerCount": 4},
  "commentCount": 2,
  "viewer": {"canEdit": true, "canWithdraw": true, "canHide": false, "canPin": false, "canComment": true, "canPray": false, "hasPrayed": false, "canUpdatePrayerOutcome": true}
}
```

(Other fields as above.)

**Comment**:

```json
{
  "id": "0193…",
  "publicationId": "0193…",
  "body": "Praying with you.",
  "author": {"userId": "0193…", "displayName": "Lia"},
  "createdAt": "2026-11-28T12:05:00Z",
  "viewer": {"canWithdraw": true}
}
```

**Comment page**: `{"items": [/* Comment */], "page": 0, "pageSize": 50, "total": 2, "totalPages": 1}`, oldest first.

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

- `kind`: `post`, `share`, `announcement`, or `prayer`. Omit for every kind.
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

### Prayer outcome

`PUT /publications/{publication_id}/prayer-outcome` → Publication.

```json
{"outcome": "answered", "answer_note": "She is home."}
```

`outcome` is `ongoing` or `answered`. `answer_note` is optional, up to 1000 characters, `answered` only; blank becomes `null`. Unknown fields are refused (`422`).

### Pray

`PUT /publications/{publication_id}/prayed` → Publication (no body). Idempotent.

### List comments

`GET /publications/{publication_id}/comments?page=0&page_size=50` → Comment page. `page_size`: 1–100.

### Add a comment

`POST /publications/{publication_id}/comments` → `201` Comment.

```json
{"body": "Praying with you."}
```

`body` is 1–1000 characters and may not be blank.

### Withdraw a comment

`POST /publications/{publication_id}/comments/{comment_id}/withdraw` → `204`. Idempotent for the author.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_PUBLICATION_KIND` | `kind` is not `post`, `share`, `announcement`, or `prayer` (publish, list filter, audience options) |
| 400 | `FELLOWSHIP_INVALID_AUDIENCE` | Unknown scope; `fellowship` with Groups; `groups` with none or with duplicates |
| 400 | `FELLOWSHIP_LESSON_DATE_NOT_ALLOWED` | `lesson_date` on a Post or Announcement |
| 400 | `FELLOWSHIP_PUBLICATION_NOT_PINNABLE` | Pinning anything but an Announcement |
| 400 | `FELLOWSHIP_NOT_A_PRAYER_REQUEST` | Praying for, or setting the outcome of, anything but a Prayer request |
| 400 | `FELLOWSHIP_INVALID_PRAYER_OUTCOME` | `outcome` is not `ongoing` or `answered`; `answer_note` with `ongoing` |
| 400 | — | Blank comment or publication `body` after trimming |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | The audience is not available to the caller for this kind; editing or withdrawing someone else's publication; editing or setting an outcome after losing the right to publish there; setting someone else's outcome; hiding or pinning outside the caller's scope; reading or adding to a thread through the own-content path; withdrawing someone else's comment |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists (mutations) |
| 404 | `FELLOWSHIP_GROUP_NOT_FOUND` | An audience Group does not exist in this Fellowship |
| 404 | `FELLOWSHIP_PUBLICATION_NOT_FOUND` | No such publication, withdrawn, or not readable by the caller |
| 404 | `FELLOWSHIP_COMMENT_NOT_FOUND` | No such comment on this publication, withdrawn, or in a thread the caller may not read |
| 409 | `FELLOWSHIP_GROUP_ARCHIVED` | Publishing to, or editing, pinning, commenting on, praying for, or setting the outcome of a publication addressed to, an archived Group |
| 409 | `FELLOWSHIP_PUBLICATION_HIDDEN` | Editing, pinning, commenting on, praying for, or setting the outcome of a hidden publication |
| 409 | `FELLOWSHIP_PRAYER_ANSWERED` | Praying for an answered Prayer request (for the first time) |
| 422 | — | Request validation (lengths, unknown edit fields) |

## Not in this contract

- Gatherings (ROO-135). They will add a kind and reuse the publication and comment routes.
- Public publication and anonymous reduced reads (ROO-139). Every publication here is internal. Public reads must omit comments and prayer-participant identities.
- Reports, the platform moderation queue, un-hiding, and hiding single comments (ROO-145).
- Editing a comment, replies, and listing who prayed.
- Notifications for new Announcements (ROO-143, ROO-150), and the author's comment and prayer notifications. Posts and Shares never push.
- Account deletion and the "此帳號已刪除" author label (ROO-148).
