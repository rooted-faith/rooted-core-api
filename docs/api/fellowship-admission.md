# Fellowship admission: HTTP contract

Contract for Fellowship invitations and admission applications ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-125). The Flutter App (ROO-126) and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-125-fellowship-invitations-checklist.md](../migrations/roo-125-fellowship-invitations-checklist.md).

**Accepted target revision — 2026-12-02:** [Invitation management revision](fellowship-invitation-management-revision.md) supersedes the product requirements for required invitation names, visible inactive invitations, permanent-link allowances, and usage metadata. The routes below describe the currently shipped API until the revision is implemented; do not assume its target fields or errors already exist.

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case.

## Rules

- Only an **Owner** or **Admin** of the Fellowship can issue, list, or revoke invitations and list, approve, or reject applications. Group Leaders and Members cannot.
- An invitation targets **only a Fellowship**. It never picks a Group. Everyone admitted starts as an unassigned `member`.
- Each invitation has its own `admissionPolicy`: `direct` (join right away) or `approval` (queue an application).
- `validity` is `7d` (default), `30d`, or `permanent`. The server sets `expiresAt` from its own clock when the invitation is issued. `permanent` has `expiresAt: null`.
- **Link and QR code are the same thing.** Both carry the invitation `token`. The App builds the link and draws the QR code from that one token. Revoking or expiring the invitation breaks both at once.
- One active invitation can admit many people. Reuse never skips the Covenant, the capacity limit, reentry restrictions, or the duplicate-membership check.
- The Covenant must be accepted explicitly (`covenant_accepted: true`) when joining or applying.
- Capacity (system setting `fellowship.max_active_members`, default 50) is checked when a person is actually admitted: at direct join, or at approval. It is **not** checked when an application is submitted.
- One pending application per person per Fellowship. A rejected or cancelled person may apply again through a valid invitation.
- A pending application stays reviewable after its invitation expires or is revoked. Revocation stops new entry, not decisions already queued.
- If a person with a pending application joins through a `direct` invitation, that application becomes `cancelled`.
- A person removed by an Owner/Admin has a reentry restriction. They cannot join or apply through any invitation until an Owner/Admin lifts it ([fellowship-departure.md](fellowship-departure.md)). Someone who left voluntarily has no restriction and can rejoin through any valid invitation.
- A join that was waiting while the invitation was revoked or expired is refused: the invitation is checked again once the request holds the Fellowship lock.
- Concurrent requests cannot overfill the Fellowship, create two memberships for one person, queue two pending applications for one person, or approve one application twice.

## Invitation routes (Owner/Admin)

**Shipped (ROO-192):** invitation `name`. **Shipped (ROO-191):** `fellowshipDescription` on the preview; see [fellowship.md](fellowship.md). Persistence of `name`: [docs/migrations/roo-192-invitation-name-checklist.md](../migrations/roo-192-invitation-name-checklist.md).

### Issue

```
POST /api/v1/fellowships/{fellowshipId}/invitations
{"admission_policy": "approval", "validity": "30d", "name": "Sunday newcomers"}
```

`admission_policy` and `name` are required. `validity` defaults to `7d`. `name` is trimmed, then must be 1–40 characters; missing, `null`, blank, or longer is `422`. It is an internal Owner/Admin label, not a greeting.

Response `200` — **Invitation**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "name": "Sunday newcomers",
  "token": "q3V…",
  "admissionPolicy": "approval",
  "validity": "30d",
  "status": "active",
  "expiresAt": "2026-12-28T12:00:00Z",
  "revokedAt": null,
  "createdAt": "2026-11-28T12:00:00Z"
}
```

`status` is computed on every read: `revoked` if `revokedAt` is set, else `expired` once `expiresAt` has passed, else `active`. Revoking or expiring keeps the name.

### List

```
GET /api/v1/fellowships/{fellowshipId}/invitations
```

Response `200`: `{"items": [Invitation, …]}`, newest first, including expired and revoked ones. Every invitation has a `name`.

### Revoke

```
POST /api/v1/fellowships/{fellowshipId}/invitations/{invitationId}/revoke
```

Response `200`: the Invitation with `status: "revoked"` and its `name`. Idempotent: revoking again keeps the first `revokedAt`.

## Invitee routes

### Resolve a link or QR code

```
GET /api/v1/fellowship-invitations/{token}
```

Response `200` — **Invitation preview**:

```json
{
  "fellowshipId": "0193…",
  "fellowshipName": "Northside",
  "fellowshipDescription": "We meet on Sundays after service.",
  "admissionPolicy": "direct",
  "expiresAt": "2026-12-05T12:00:00Z",
  "viewerState": "can_join"
}
```

`fellowshipDescription` is the Fellowship introduction (`string` or `null`). `viewerState` is `can_join`, `member`, `pending_application`, or `reentry_restricted`. Resolving never shows the invitation `name`, member lists, or other invitations.

### Join (direct) or apply (approval)

```
POST /api/v1/fellowship-invitations/{token}/join
{"covenant_accepted": true}
```

Response `200` — **Admission**:

- Direct invitation: `{"outcome": "admitted", "fellowship": Fellowship, "application": null}`. `fellowship` is the usual Fellowship object from `GET /api/v1/fellowships/{id}` with `role: "member"`.
- Approval invitation: `{"outcome": "pending_approval", "fellowship": null, "application": Application}`.

## Application routes (Owner/Admin)

**Application**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "userId": "0193…",
  "displayName": "Grace",
  "status": "pending",
  "createdAt": "2026-11-28T12:00:00Z",
  "decidedAt": null
}
```

`status` is `pending`, `approved`, `rejected`, or `cancelled`.

```
GET  /api/v1/fellowships/{fellowshipId}/applications?status=pending
POST /api/v1/fellowships/{fellowshipId}/applications/{applicationId}/approve
POST /api/v1/fellowships/{fellowshipId}/applications/{applicationId}/reject
```

- List: `{"items": [Application, …]}`, oldest first. `status` is `pending` (default), `approved`, `rejected`, `cancelled`, or `all`.
- Approve: admits the applicant as an unassigned `member` and returns the Application with `status: "approved"`. A refused approval (`FELLOWSHIP_FULL`, `FELLOWSHIP_ALREADY_MEMBER`, `FELLOWSHIP_REENTRY_RESTRICTED`) leaves the application `pending`. It stays queued until approved later or rejected.
- Reject: returns the Application with `status: "rejected"`.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_COVENANT_REQUIRED` | Join/apply without `covenant_accepted: true` |
| 400 | `FELLOWSHIP_INVALID_ADMISSION_POLICY` | `admission_policy` not `direct` or `approval` |
| 400 | `FELLOWSHIP_INVALID_INVITATION_VALIDITY` | `validity` not `7d`, `30d`, or `permanent` |
| 400 | `FELLOWSHIP_INVALID_APPLICATION_STATUS` | Unknown `status` filter |
| 422 | — | Invitation `name` missing, blank after trim, or longer than 40 characters |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not in this Fellowship (management routes) |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller is a Group Leader or Member, not an Owner/Admin |
| 404 | `FELLOWSHIP_INVITATION_NOT_FOUND` | Unknown token, or invitation id not in this Fellowship |
| 404 | `FELLOWSHIP_APPLICATION_NOT_FOUND` | Application id not in this Fellowship |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists |
| 409 | `FELLOWSHIP_FULL` | Admitting would pass the capacity limit |
| 409 | `FELLOWSHIP_ALREADY_MEMBER` | The person already has an active membership |
| 409 | `FELLOWSHIP_REENTRY_RESTRICTED` | The person was removed and the restriction is not lifted |
| 409 | `FELLOWSHIP_APPLICATION_PENDING` | The person already has a pending application |
| 409 | `FELLOWSHIP_APPLICATION_NOT_PENDING` | Approve/reject an application already decided or cancelled |
| 410 | `FELLOWSHIP_INVITATION_EXPIRED` | Invitation past `expiresAt` |
| 410 | `FELLOWSHIP_INVITATION_REVOKED` | Invitation revoked (wins over expired) |

## Not in this contract

- Leaving, removing members, and lifting reentry restrictions: [fellowship-departure.md](fellowship-departure.md).
- Group assignment after admission: see [fellowship-groups.md](fellowship-groups.md) (ROO-127).
- Notifications for applications and outcomes: [fellowship-notifications.md](fellowship-notifications.md).
- Renaming an invitation after issue.
- Anonymous invitation preview before sign-in.
