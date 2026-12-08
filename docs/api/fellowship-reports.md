# Fellowship reports and platform moderation: HTTP contract

Contract for Members reporting Fellowship publications and for platform Admin Users reviewing those reports ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-145, ROO-196). The Flutter report and hide actions (ROO-146), the admin console moderation queue (ROO-147, ROO-198), and the API specification in `rooted-docs` depend on this page. The human migrations are in [docs/migrations/roo-145-fellowship-reports-checklist.md](../migrations/roo-145-fellowship-reports-checklist.md) and [docs/migrations/roo-196-fellowship-report-privacy-reason-checklist.md](../migrations/roo-196-fellowship-report-privacy-reason-checklist.md). Fellowship hiding itself (Owners, Admins, Group Leaders) is in [fellowship-publications.md](fellowship-publications.md#hide).

Two different identities use this page:

- **Members** report through the member API (`/api/v1`) as signed-in End users.
- **Platform Admin Users** review through the admin API (`/admin/api/v1`) with an admin sign-in and the `support:fellowship_report` permission. A Fellowship role (Owner, Admin, Group Leader) grants nothing here, and reviewing needs no Fellowship membership.

Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case.

## Rules

- **What can be reported.** Any publication kind: Post, Share, Prayer request, Announcement, Regular gathering, One-time gathering. Comments are not reportable yet.
- **Who reports.** Any current member who reads the publication, except its author (the author withdraws instead). Authorship follows the membership: after leaving and rejoining, a person's earlier publications are no longer their own, so they report rather than withdraw them. What the caller cannot read answers `404`, exactly like a read: reporting reveals nothing. A Group Leader who may not hide a Fellowship-wide or multi-Group publication reports it.
- **One open report per person.** Repeating a report while it is open returns the same report (`201` again, same `id`), whatever the new `reason`. After a reviewer closes it, the person may report again.
- **Confidential.** No member route reads a report back. The author, Owners, Admins, and Group Leaders never see who reported, why, or that a report exists. Only platform Admin Users see the reporter.
- **A report changes nothing by itself.** It never hides, deletes, or rewrites the publication, and never suspends or removes anyone, however many reports there are. Only a hide changes what readers see.
- **No extra access.** Reporting grants the reporter nothing: after a transfer or departure they lose the publication like any reader. Platform review sees the content; Fellowship managers gain no new view.
- **Target context is kept.** A report points at its Fellowship and publication. Platform review always sees the publication as it is now (after an edit or a hide too; after a withdrawal only its target, not its text), and the Fellowship name even after dissolution.
- **Review decisions.**

  | Decision | Report becomes | Publication |
  | --- | --- | --- |
  | `dismiss` | `dismissed` | Unchanged |
  | `hide` | `content_hidden`, and so does every other report still open on the same publication | Hidden as a whole (also unpinned); the text is never changed. Already hidden: stays hidden |

  `open` is the only status that can be reviewed; `dismissed` and `content_hidden` are final. A withdrawn publication, or one in a dissolved Fellowship, cannot be hidden (`409` / `404`); dismiss its report instead.
- **Hidden means hidden everywhere.** After a platform hide, members read it as after a Fellowship hide: only the author and Owners/Admins still see it (`status: "hidden"`), nobody can respond to it, and public reads answer `404`. A Fellowship hide does not close open reports; they stay in the queue with the target status `hidden`.
- **Who hid it.** A Fellowship hide records the End user. A platform hide records no End user on the publication; the report records the Admin User (`reviewedByAdminUserId`).
- **Concurrency.** A retry or a double tap cannot create a second open report (unique in the database). Two reviewers deciding the same report at once: one wins, the other gets `409 FELLOWSHIP_REPORT_ALREADY_REVIEWED` and nothing it asked for is written. A platform hide takes the same Fellowship lock as an author's withdrawal.

## Member route

### Report a publication

`POST /api/v1/fellowships/{fellowship_id}/publications/{publication_id}/reports` → `201`

```json
{"reason": "harassment", "details": "Optional context for the reviewer"}
```

- `reason`: `spam` | `harassment` | `hate` | `sexual_content` | `violence_or_harm` | `privacy_disclosure` | `other` (show them in this order).
  - `privacy_disclosure` (zh-TW `洩露他人隱私`, en `Shares someone's private information`): the publication discloses another person's private information (ROO-196). Accepted on submission, returned in the receipt, and exposed in the platform queue and detail. The admin console must render an unknown future reason as its raw value, not fail.
- `details`: optional, at most 1000 characters, trimmed; blank is stored as none. Unknown fields answer `422`.

```json
{
  "id": "…",
  "publicationId": "…",
  "reason": "harassment",
  "status": "open",
  "createdAt": "2026-11-30T12:00:00Z"
}
```

The receipt is the caller's own report only. It never includes the publication's content or author.

Use `viewer.canReport` on a publication ([fellowship-publications.md](fellowship-publications.md#shapes)) to show the action. Show the hide action with `viewer.canHide`; a Group Leader often sees report but not hide.

## Admin routes (platform moderation queue)

Mounted at `/admin/api/v1/support/fellowship-reports`.

| Route | Permission |
| --- | --- |
| `GET ""` | `support:fellowship_report:read` |
| `GET "/{report_id}"` | `support:fellowship_report:read` |
| `POST "/{report_id}/review"` | `support:fellowship_report:update` |

### List the queue

`GET /admin/api/v1/support/fellowship-reports?status=open&page=0&page_size=20`

- `status`: `open` (default) | `dismissed` | `content_hidden`. Open reports come oldest first; reviewed ones most recently reviewed first.
- `page` from 0; `page_size` 1–100 (default 20).

```json
{
  "page": 0,
  "pageSize": 20,
  "total": 1,
  "totalPages": 1,
  "items": [
    {
      "id": "…",
      "reason": "harassment",
      "status": "open",
      "createdAt": "…",
      "reviewedAt": null,
      "target": {
        "fellowshipId": "…",
        "fellowshipName": "Northside",
        "publicationId": "…",
        "kind": "post",
        "status": "active",
        "audienceScope": "groups",
        "visibility": "internal"
      },
      "openReportCount": 2
    }
  ]
}
```

- `target.status` is the publication now: `active` | `hidden` | `withdrawn`.
- `openReportCount` counts open reports on the same publication, this one included.
- The queue never lists the reporter.

### Get a report

`GET /admin/api/v1/support/fellowship-reports/{report_id}`: the list item plus:

```json
{
  "details": "Mocks a member",
  "reviewNote": null,
  "reviewedByAdminUserId": null,
  "reporter": {"userId": "…", "displayName": "Mia"},
  "content": {
    "title": "…",
    "body": "…",
    "lessonDate": null,
    "author": {"userId": "…", "displayName": "Lia"},
    "audience": {"scope": "groups", "groups": [{"id": "…", "name": "A", "status": "active"}], "visibleToManagers": true},
    "createdAt": "…",
    "editedAt": null,
    "gathering": null
  }
}
```

- `content` is the publication exactly as its author wrote it, join link included for Gatherings (`gathering` has the same shape as in the member contract, except that `rules` and `nextStart` are always `null` here: the report shows the series-starting arrangement as published). It is `null` once the author withdrew the publication (a withdrawal means nobody reads it afterwards, platform review included) or the row is gone; `target.status` still says `withdrawn`.
- `reporter` and `content.author` are `null` after that person deleted their account.

### Review a report

`POST /admin/api/v1/support/fellowship-reports/{report_id}/review` → `200` with the updated report (same shape as Get).

```json
{"decision": "hide", "note": "Harassment of a member"}
```

- `decision`: `dismiss` | `hide`.
- `note`: optional internal note, at most 1000 characters, trimmed. Members never see it. On `hide`, every report closed with it gets the same note and reviewer.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_REPORT_REASON` | Unknown `reason` |
| 400 | `FELLOWSHIP_INVALID_REPORT_STATUS` | Queue `status` is not `open`, `dismissed`, or `content_hidden` |
| 400 | `FELLOWSHIP_INVALID_REPORT_DECISION` | `decision` is not `dismiss` or `hide` |
| 401 | — | Member route: not signed in, or the credential has no End user. Admin routes: no admin sign-in (an End-user token, even a Fellowship Owner's, is not one) |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Reporter is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_OWN_PUBLICATION_REPORT` | Reporting your own publication |
| 403 | — | Admin routes: the Admin User lacks the `support:fellowship_report` permission the route needs |
| 404 | `FELLOWSHIP_PUBLICATION_NOT_FOUND` | No such publication, withdrawn, from another Fellowship, or not readable by the reporter |
| 404 | `FELLOWSHIP_REPORT_NOT_FOUND` | No such report |
| 404 | `FELLOWSHIP_NOT_FOUND` | `hide` on a report from a dissolved Fellowship |
| 409 | `FELLOWSHIP_REPORT_ALREADY_REVIEWED` | The report is no longer open (including losing a concurrent review) |
| 409 | `FELLOWSHIP_PUBLICATION_WITHDRAWN` | `hide` on a publication its author withdrew |
| 422 | — | Request validation (lengths, unknown fields) |

## Admin console setup (permissions and menu)

In staging, production, or any database with real Admin Users, run `uv run python -m portal.cli.main sync-rbac` (insert-only, safe to repeat). `init-rbac` is for empty / development databases only: it deletes every role and user-role assignment. See [docs/operations/rbac-sync.md](../operations/rbac-sync.md).

Either command adds:

| Field | Value |
| --- | --- |
| Resource code | `support:fellowship_report` |
| Key | `SUPPORT_FELLOWSHIP_REPORT` |
| Parent | Support Management (`support`) |
| Menu path | `/support/fellowship-reports` |
| Icon | `MdReport` |
| Sequence | 14 |
| Names | zh-TW 團契檢舉 · zh-CN 团契举报 · en Fellowship Reports |
| Permissions | `support:fellowship_report:read` (queue, detail), `support:fellowship_report:update` (review) |

The `admin` role receives every permission. Give other roles `read` alone for a view-only reviewer, in the Admin console (`sync-rbac` grants only `admin`).

## Not in this contract

- Reporting comments, un-hiding, and any per-Group hide.
- Telling the reporter or the author the outcome (no notification, no inbox). The reporter's receipt status is not re-readable.
- Suspending or removing an account from the queue; deletion of reports with the reporter's account (ROO-148 decides retention).
- Push or email to platform Admin Users about new reports.
