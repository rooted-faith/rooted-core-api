# Fellowship Member care: HTTP contract

Contract for Member care (成員關懷): a member's own care request, and the follow-up that Owners, Admins, and Group Leaders track ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-141). Persistence and the human migration are in [docs/migrations/roo-141-fellowship-care-checklist.md](../migrations/roo-141-fellowship-care-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. `userId` is the End user id (`app.user.id`).

## Rules

- **Two separate records.** A member's **request** (open or cancelled) and the managers' **tracking** (`pending`, `following_up`, `completed`) are stored apart. No action on one writes the other:
  - Acknowledging a request does not cancel it.
  - Completing tracking does not cancel or hide an open request.
  - Submitting or cancelling a request does not change tracking.
- **Who may do what.**

  | Operation | Owner | Admin | Group Leader | Member |
  | --- | --- | --- | --- | --- |
  | Submit, read, cancel own request | Yes | Yes | Yes | Yes |
  | List, read, acknowledge, track, clear tracking of others | Whole Fellowship | Whole Fellowship | Members of the Group they lead | No |

  An Owner or Admin who is in a Group also leads it, but already has the whole Fellowship.
- **Nobody manages their own care.** A manager's own request goes to the other managers. `…/care/members/{own id}` answers `403`, and the list leaves the caller out. So a Fellowship's only manager (an Owner with no Admin, not leading a Group with another leader) can still request care, but nobody in the App can acknowledge or track it. Appointing an Admin fixes that.
- **Unassigned members** are managed by Owners and Admins only.
- **The member never sees tracking.** `GET …/care/request` returns the request only. Tracking is not a status other members can see either. Other members cannot read anyone's care.
- **Authority follows the current membership on every call.** A transfer, a Group archive, a role change, leaving, or removal changes who may read and act at once. After a transfer the new Group's leaders see the record, and the old Group's leaders get `403`.
- **Records belong to one membership.** When someone leaves or is removed, their care records leave every view. If they rejoin, they start with no request and no tracking.
- **No free text and no inference.** Requests and tracking hold no notes. Nothing is derived from devotion counts, streaks, or other App activity.
- **Retries are safe.** Submitting again returns the open request. A second acknowledgement keeps the first actor and time. Setting the same tracking status again changes nothing. Clearing with no tracking answers the same record again.
- **No tracking is not completed.** `tracking: null` means nobody is following up. `completed` means somebody did. Clearing soft-deletes the active row; the next identify starts a new one (`identified*` is that new write).
- **Concurrency.** Every change locks the Fellowship first, the same lock admission, Group administration, and departure take.
- **Notifications.** A new request pushes `care.requested` with generic text to the member's Group Leaders, or to Owners/Admins when the member has no Group or leads it alone. A retried submit sends nothing. Clearing tracking never notifies. See [fellowship-notifications.md](fellowship-notifications.md).

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_CARE_STATUS` | Tracking status is not `pending`, `following_up`, or `completed` |
| 403 | `FELLOWSHIP_NOT_MEMBER` | The caller is not a current member of this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | The caller may not manage this member's care (wrong role, other Group, Unassigned member for a Group Leader, or self) |
| 404 | `FELLOWSHIP_NOT_FOUND` | Write to a Fellowship that does not exist or was dissolved |
| 404 | `FELLOWSHIP_MEMBER_NOT_FOUND` | `{userId}` is not a current member |
| 404 | `FELLOWSHIP_CARE_REQUEST_NOT_FOUND` | Cancel or acknowledge with no open request |

## Own request

### Read my request

```
GET /api/v1/fellowships/{fellowshipId}/care/request
```

Response `200`. `request` is `null` when there is no open request.

```json
{
  "request": {
    "id": "0193…",
    "status": "open",
    "requestedAt": "2026-11-28T12:00:00Z",
    "acknowledgedAt": "2026-11-28T12:05:00Z",
    "acknowledgedByUserId": "0193…"
  }
}
```

### Request care

```
POST /api/v1/fellowships/{fellowshipId}/care/request
```

No body. Response `200` with the open request (shape of `request` above). If one is already open, it is returned unchanged.

### Cancel my request

```
DELETE /api/v1/fellowships/{fellowshipId}/care/request
```

Response `204`. A later request is a new one with no acknowledgement.

## Care managers

A **care record** is one member's request and tracking side by side:

```json
{
  "userId": "0193…",
  "displayName": "Mark",
  "groupId": "0193…",
  "request": {"id": "0193…", "status": "open", "requestedAt": "…", "acknowledgedAt": null, "acknowledgedByUserId": null},
  "tracking": {
    "status": "following_up",
    "identifiedAt": "2026-11-28T12:00:00Z",
    "identifiedByUserId": "0193…",
    "updatedAt": "2026-11-28T13:00:00Z",
    "updatedByUserId": "0193…"
  }
}
```

`request` is `null` when there is no open request, and `tracking` is `null` when nobody is following up (never identified, or cleared). `groupId` is `null` for an Unassigned member. There is one active tracking per membership and no history: while a row is active, `identified*` is the first write of that row and stays the same even when status moves from `completed` back to `pending`. After a clear, the next identify starts a new row. `updated*` is the last status change on the active row.

### Status-to-UI mapping

The request and tracking show as two separate rows. "Responded" is derived from `acknowledgedAt` only; there is no responded status.

| Data | Manager sees | Member sees (own request only) |
| --- | --- | --- |
| `request: null` | 無主動請求 | 希望有人關心你嗎？ |
| `request.status: open`, `acknowledgedAt: null` | 主動請求關懷 | 你已提出關懷請求 · 等待帶領者回應 |
| `request.status: open`, `acknowledgedAt` set | 請求已回應 | 你已提出關懷請求 · 帶領者已回應 |
| `tracking: null` | 尚無追蹤 | (never shown) |
| `tracking.status: pending` | 待關懷 | (never shown) |
| `tracking.status: following_up` | 跟進中 | (never shown) |
| `tracking.status: completed` | 已完成 | (never shown) |

### List care records

```
GET /api/v1/fellowships/{fellowshipId}/care/members
```

Owner/Admin: the whole Fellowship. Group Leader: the Group they lead. Lists only members with an open request or tracking, sorted by display name. Response `200`: `{"items": [<care record>, …]}`. A member who leads no Group gets `403 FELLOWSHIP_PERMISSION_DENIED`.

### Read one member's care

```
GET /api/v1/fellowships/{fellowshipId}/care/members/{userId}
```

Response `200` with a care record, which may have both `request` and `tracking` `null`.

### Acknowledge a request

```
POST /api/v1/fellowships/{fellowshipId}/care/members/{userId}/acknowledgement
```

No body. Records the first acknowledging manager and time. The request stays `open`. Response `200` with the care record.

### Identify a need or change tracking

```
PUT /api/v1/fellowships/{fellowshipId}/care/members/{userId}/tracking
```

```json
{"status": "pending"}
```

`status` is `pending`, `following_up`, or `completed`. Works with or without an open request. The first write identifies the need. Later writes move between any two states, `completed` back to `pending` included. Response `200` with the care record.

### Clear tracking

```
DELETE /api/v1/fellowships/{fellowshipId}/care/members/{userId}/tracking
```

No body. Response `200` with the care record and `tracking: null`.

- The open or cancelled request and its acknowledgement stay exactly as they were.
- Idempotent: clearing with no tracking answers `200` with the same record.
- Does not send `care.requested` or any other notification.
- Same authority as tracking. Takes the Fellowship lock.
