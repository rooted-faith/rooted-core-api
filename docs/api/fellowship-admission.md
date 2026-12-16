# Fellowship admission: HTTP contract

Contract for Fellowship invitations and admission applications ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-125). The Flutter App (ROO-126) and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-125-fellowship-invitations-checklist.md](../migrations/roo-125-fellowship-invitations-checklist.md) and, for dismissed results, [docs/migrations/roo-324-application-dismissal-checklist.md](../migrations/roo-324-application-dismissal-checklist.md).

**Implemented revision — ROO-221:** [Invitation management revision](fellowship-invitation-management-revision.md) is the shipped management contract: optional names, active-only lists, creator/`usageCount` metadata, and one active permanent invitation per admission policy. Persistence apply steps: [docs/migrations/roo-221-invitation-management-revision-checklist.md](../migrations/roo-221-invitation-management-revision-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case.

## Rules

- Only an **Owner** or **Admin** of the Fellowship can issue, list, or revoke invitations and list, approve, or reject applications. Group Leaders and Members cannot.
- An applicant reads only their own latest applications and their own status in one Fellowship, withdraws only their own pending one, and dismisses only their own rejected result, through [My applications](#my-applications-applicant). Those routes give no access to the Owner/Admin routes.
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
- An applicant can withdraw their own pending application ([Withdraw](#withdraw-a-pending-application)). It also becomes `cancelled`, and no later approval can admit them through it.
- A person removed by an Owner/Admin has a reentry restriction. They cannot join or apply through any invitation until an Owner/Admin lifts it ([fellowship-departure.md](fellowship-departure.md)). Someone who left voluntarily has no restriction and can rejoin through any valid invitation.
- A join that was waiting while the invitation was revoked or expired is refused: the invitation is checked again once the request holds the Fellowship lock.
- Concurrent requests cannot overfill the Fellowship, create two memberships for one person, queue two pending applications for one person, or approve one application twice. A withdrawal and an Owner/Admin decision on the same application cannot both succeed: whichever takes the Fellowship lock first wins, and the other is refused.

## Invitation routes (Owner/Admin)

**Shipped (ROO-221):** optional `name`, `creator`, `usageCount`, active-only lists, and per-policy permanent limits. Legacy named creates from ROO-192 remain compatible. **Shipped (ROO-191):** `fellowshipDescription` on the preview; see [fellowship.md](fellowship.md).

### Issue

```
POST /api/v1/fellowships/{fellowshipId}/invitations
{"admission_policy": "approval", "validity": "permanent"}
```

`admission_policy` is required. `validity` defaults to `7d`. `name` is optional; when sent it is trimmed and must be 1–40 characters (blank or longer is `422`). New clients omit `name`.

Each Fellowship may have one active permanent invitation per `admission_policy`. A same-policy conflict returns `409` with `error_code: "FELLOWSHIP_PERMANENT_INVITATION_EXISTS"`. Finite validity does not use either permanent allowance.

Response `200` — **Invitation**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "name": null,
  "token": "q3V…",
  "admissionPolicy": "approval",
  "validity": "permanent",
  "status": "active",
  "expiresAt": null,
  "revokedAt": null,
  "createdAt": "2026-11-28T12:00:00Z",
  "creator": {"userId": "0193…", "displayName": "Grace"},
  "usageCount": 0
}
```

`status` is computed on every read: `revoked` if `revokedAt` is set, else `expired` once `expiresAt` has passed, else `active`. `creator.userId` / `displayName` are nullable after account deletion. `usageCount` is cumulative successful admissions and never decreases.

### List

```
GET /api/v1/fellowships/{fellowshipId}/invitations
```

Response `200`: `{"items": [Invitation, …]}`, newest first, **active only** (server clock). Expired and revoked invitations are omitted from management lists but remain for invitee errors and pending application decisions.

### Revoke

```
POST /api/v1/fellowships/{fellowshipId}/invitations/{invitationId}/revoke
```

Response `200`: the Invitation with `status: "revoked"` and its retained `usageCount`. Idempotent: revoking again keeps the first `revokedAt`. Revoking a permanent invitation releases that policy's allowance; the next list omits it.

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

## My applications (applicant)

**ROO-322.** The caller's own current application states, for the Applied (`已申請`) view of My Fellowships. It works for a person who belongs to no Fellowship.

```
GET /api/v1/fellowship-applications
```

No parameters and no paging. Response `200`:

```json
{
  "items": [
    {
      "id": "0193…",
      "fellowshipId": "0193…",
      "fellowshipName": "Northside",
      "status": "pending",
      "createdAt": "2026-12-15T12:00:00Z",
      "decidedAt": null
    }
  ]
}
```

- `id` identifies this **attempt**; applying again creates a new `id`. `fellowshipId` appears at most once in the list.
- `status` is `pending` or `rejected` only. `decidedAt` is the rejection time, and `null` while pending.
- **Latest attempt only.** Each Fellowship is represented by the caller's newest attempt. When that attempt is approved or cancelled, the Fellowship is absent; an older rejection never comes back.
- **Memberships are not here.** A Fellowship the caller belongs to is in `GET /api/v1/fellowships`, which is unchanged, and never in this list. A rejection from before a membership also stays absent after that membership ends.
- **Dismissed results are not here.** Once the caller [dismisses](#dismiss-a-rejected-result) the latest rejection, the Fellowship is absent on every device until they apply again.
- A dissolved Fellowship is absent.
- **Order:** pending first, newest `createdAt` first; then rejected, newest `decidedAt` first. Ties are broken by `id`, highest first.
- A rejected result does not expire. Reading it does not remove it; only dismissing it, a newer attempt, or a membership does.
- Nothing to show is `{"items": []}`, not an error. The only refusal is `401`: not signed in, or the credential has no End user.
- The response never has other applicants, the reviewer, member lists, or invitation data.

**Notification consumers.** An `application.decided` push is not proof of the current state. Resolve it with [My status](#my-status-in-one-fellowship), as described in [Opening an application decision](fellowship-notifications.md#opening-an-application-decision).

### My status in one Fellowship

**ROO-326.** What one Fellowship is to the caller now, with the reason when there is nothing to open.

```
GET /api/v1/fellowships/{fellowshipId}/my-status
```

Response `200`:

```json
{ "fellowshipId": "0193…", "status": "rejected", "applicationId": "0195…" }
```

| `status` | Meaning |
| --- | --- |
| `member` | The caller is a member |
| `pending` | Their latest application waits for a decision |
| `rejected` | Their latest application was rejected and is still in their list |
| `dismissed` | It was rejected and they removed the result |
| `withdrawn` | They withdrew their latest application |
| `membership_ended` | They were a member and are not now |
| `dissolved` | The Fellowship was dissolved, and they had applied or been a member |
| `unavailable` | None of these, or no such Fellowship |

- **The latest event wins.** A newer application replaces an ended membership, and a membership replaces an older application. An older rejection never comes back.
- `applicationId` is set only for `pending` and `rejected`. It is the `id` in the list above.
- **Removal is not named.** Leaving and being removed both give `membership_ended`.
- **No probing.** A caller with no relation gets `unavailable` for a real, dissolved, or unknown Fellowship alike. The answer never has the Fellowship's name, the reviewer, or other people.
- The only refusals are `401` and, for an id that is not a UUID, `422`. An App should treat a `status` it does not know as `unavailable`.

### Withdraw a pending application

**ROO-323.** The applicant takes back their own pending application.

```
POST /api/v1/fellowship-applications/{applicationId}/withdraw
```

No body. `applicationId` is the `id` from the list above, or from the Application returned when applying. Response `200`: the [Application](#application-routes-owneradmin) with `status: "cancelled"` and `decidedAt` set to the withdrawal time.

| State of that attempt | Answer | What the App does |
| --- | --- | --- |
| Pending | `200`, now `cancelled` | Remove it from Applied |
| Already withdrawn by the caller | `200`, same body, first `decidedAt` kept | Same as above; safe to retry after a timeout |
| Approved, rejected, or cancelled by a direct join, and the caller is a member now | `409 FELLOWSHIP_ALREADY_MEMBER` | Nothing was undone. Reload both lists and show the Fellowship in Joined |
| Approved, rejected, or cancelled by a direct join, and the caller is **not** a member now | `409 FELLOWSHIP_APPLICATION_NOT_PENDING` | Reload both lists and show the current state |
| Unknown id, or another person's application | `404 FELLOWSHIP_APPLICATION_NOT_FOUND` | Reload the list |
| The Fellowship was dissolved | `404 FELLOWSHIP_NOT_FOUND` | Reload the list; the application is gone too |

- A dissolved Fellowship answers `404 FELLOWSHIP_NOT_FOUND` whatever the attempt's state, including a repeated withdrawal.
- Only `200` means withdrawn. Withdrawal never ends a membership; leaving is a separate action ([fellowship-departure.md](fellowship-departure.md)).
- It applies to **one attempt**. Repeating an old withdrawal after applying again does not touch the new application.
- The Fellowship leaves the applicant's list, and an older rejection does not come back. Owners and Admins no longer see the application in their default `pending` list; approving or rejecting it is `409 FELLOWSHIP_APPLICATION_NOT_PENDING`.
- Applying again needs a valid invitation and passes every normal rule: Covenant, reentry restriction, and capacity at admission.
- No notification is sent.

### Dismiss a rejected result

**ROO-324.** The applicant removes a rejected result from their own list. The choice is stored with their account, so it holds across reloads, sessions, and devices.

```
POST /api/v1/fellowship-applications/{applicationId}/dismiss
```

No body. `applicationId` is the `id` from the list above. Response `200`: the [Application](#application-routes-owneradmin), unchanged and still `status: "rejected"`.

| State of that attempt | Answer | What the App does |
| --- | --- | --- |
| Rejected | `200` | Remove it from Applied |
| Rejected and already dismissed | `200`, same body | Same as above; safe to retry after a timeout |
| Pending, approved, or cancelled | `409 FELLOWSHIP_APPLICATION_NOT_REJECTED` | Nothing changed. Reload both lists and show the current state |
| Unknown id, or another person's application | `404 FELLOWSHIP_APPLICATION_NOT_FOUND` | Reload the list |

- It applies to **one attempt**. A late dismissal of an old rejection answers `200` but never hides a newer application or its decision, so after `200` remove only the row with that `id`.
- An older rejection of the same Fellowship does not come back, dismissed or not.
- It changes only the applicant's list. Owners and Admins still see the application as `rejected`, and nothing tells them it was dismissed. Memberships and other applications are untouched.
- It also answers `200` when the Fellowship was dissolved or the caller has since become a member; the result was already absent from the list.
- Applying again through a valid invitation works as before and shows the new attempt. Dismissing first is not required.
- No notification is sent.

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

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen. Not being signed in, or a credential with no End user, is the usual `401` on every route and follows the normal sign-in handling.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_COVENANT_REQUIRED` | Join/apply without `covenant_accepted: true` |
| 400 | `FELLOWSHIP_INVALID_ADMISSION_POLICY` | `admission_policy` not `direct` or `approval` |
| 400 | `FELLOWSHIP_INVALID_INVITATION_VALIDITY` | `validity` not `7d`, `30d`, or `permanent` |
| 400 | `FELLOWSHIP_INVALID_APPLICATION_STATUS` | Unknown `status` filter |
| 422 | — | Invitation `name` provided but blank after trim, or longer than 40 characters |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not in this Fellowship (management routes) |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller is a Group Leader or Member, not an Owner/Admin |
| 404 | `FELLOWSHIP_INVITATION_NOT_FOUND` | Unknown token, or invitation id not in this Fellowship |
| 404 | `FELLOWSHIP_APPLICATION_NOT_FOUND` | Application id not in this Fellowship, or withdrawing or dismissing an application that is not the caller's |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists |
| 409 | `FELLOWSHIP_FULL` | Admitting would pass the capacity limit |
| 409 | `FELLOWSHIP_ALREADY_MEMBER` | The person already has an active membership, including when they withdraw an application after being admitted |
| 409 | `FELLOWSHIP_REENTRY_RESTRICTED` | The person was removed and the restriction is not lifted |
| 409 | `FELLOWSHIP_APPLICATION_PENDING` | The person already has a pending application |
| 409 | `FELLOWSHIP_APPLICATION_NOT_PENDING` | Approve/reject an application already decided or cancelled, or withdraw one that was already decided |
| 409 | `FELLOWSHIP_APPLICATION_NOT_REJECTED` | Dismissing an application that is pending, approved, or cancelled |
| 409 | `FELLOWSHIP_PERMANENT_INVITATION_EXISTS` | An active permanent invitation already exists for that admission policy |
| 410 | `FELLOWSHIP_INVITATION_EXPIRED` | Invitation past `expiresAt` |
| 410 | `FELLOWSHIP_INVITATION_REVOKED` | Invitation revoked (wins over expired) |

## Not in this contract

- Leaving, removing members, and lifting reentry restrictions: [fellowship-departure.md](fellowship-departure.md).
- Group assignment after admission: see [fellowship-groups.md](fellowship-groups.md) (ROO-127).
- Notifications for applications and outcomes: [fellowship-notifications.md](fellowship-notifications.md).
- Renaming an invitation after issue.
- Anonymous invitation preview before sign-in.
