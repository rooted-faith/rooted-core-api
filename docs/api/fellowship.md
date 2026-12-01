# Fellowship create, read, and settings: HTTP contract

Contract for creating and reading Fellowships, Primary Fellowship preference, Covenant acceptance, Owner/Admin settings updates, and homepage membership and capacity metadata ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-123, ROO-191, ROO-195). Groups and the directory are in [fellowship-groups.md](fellowship-groups.md). Invitations and admission are in [fellowship-admission.md](fellowship-admission.md). Persistence for `description` is in [docs/migrations/roo-191-fellowship-description-checklist.md](../migrations/roo-191-fellowship-description-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case.

## Rules

- Creating a Fellowship requires explicit Covenant acceptance (`covenant_accepted: true`). The creator becomes the sole Owner.
- **Name.** New writes trim, then require 1–30 characters. A longer name saved before ROO-191 still reads; it must be shortened only when an update sends `name`.
- **Description (ROO-191).** Optional introduction. `string` or `null`. Fellowships that never set one read `null`. Blank after trimming clears to `null`. At most 300 characters after trimming.
- **Discoverability.** `public` or `private`. It marks future search eligibility only. It never changes which publications anyone reads, and there is still no search.
- **Who may change settings.** Owner or Admin only. Group Leaders, Members, departed users, and dissolved Fellowships are refused as below.
- Every settings change takes the Fellowship lock, like every other Fellowship mutation.

## Fellowship object

Returned by create, list items, get, covenant, settings PATCH, and the `fellowship` field on an admission:

```json
{
  "id": "0193…",
  "name": "Northside",
  "description": "We meet on Sundays after service.",
  "discoverability": "private",
  "role": "owner",
  "covenantAcceptedAt": "2026-11-28T12:00:00Z",
  "isPrimary": true,
  "activeMemberCount": 7,
  "operatingGroupCount": 2,
  "capacity": {
    "maxActiveMembers": 50,
    "maxGroupMembers": 15
  },
  "myGroup": {
    "id": "0193…",
    "name": "Young adults",
    "memberCount": 2,
    "isGroupLeader": true
  }
}
```

- `description` may be `null`.
- `activeMemberCount`: current active members, everyone counted once, managers included.
- `operatingGroupCount`: Groups with `status: active`. `0` is a valid state.
- `capacity`: the live system settings `fellowship.max_active_members` and `fellowship.max_group_members`, read on every response. Clients must not hard-code 50 or 15.
- `myGroup`: the caller's own operating Group, or `null` when they have none (Unassigned Member, or an Owner/Admin outside every Group). `memberCount` counts active members in that Group (managers included). `isGroupLeader` is `true` for a Group Leader and for an Owner/Admin in a Group. Leadership is `role` plus `myGroup.isGroupLeader`.

**Counts versus the directory.** Every current member reads these counts, including a Member whose directory shows only their Group and an Unassigned Member whose directory is empty. Counts carry no names, ids, or per-Group breakdown beyond the caller's own Group. Never compute a total from a directory list; the list may be scoped (see `visibleScope` in [fellowship-groups.md](fellowship-groups.md)). `isPrimary` and Primary Fellowship behavior are unchanged. A non-member still gets `403 FELLOWSHIP_NOT_MEMBER`.

## Routes

### Create

```
POST /api/v1/fellowships
{"name": "Hillside", "description": "A new plant.", "discoverability": "private", "covenant_accepted": true}
```

`description` is optional. `discoverability` defaults to `private`.

Response `200` — Fellowship object (caller is Owner).

### List / get / Primary / Covenant

- `GET /api/v1/fellowships` — Fellowships the caller belongs to, plus `primaryFellowshipId`.
- `GET /api/v1/fellowships/{fellowshipId}` — one Fellowship the caller belongs to.
- `PUT /api/v1/fellowships/primary` — set or clear Primary (`{"fellowship_id": "…"}` or `null`).
- `POST /api/v1/fellowships/{fellowshipId}/covenant` — accept the Covenant for an existing membership.

### Update settings (ROO-191)

```
PATCH /api/v1/fellowships/{fellowshipId}
{"name": "Northside Church", "description": "Young families near the river.", "discoverability": "public"}
```

- Owner or Admin only. Response `200`: the caller's Fellowship object.
- Every field is optional. A field left out does not change. `{}` changes nothing and answers `200`.
- `name`: trimmed, then 1–30 characters. `null`, blank, or longer is `422`.
- `description`: trimmed, at most 300 characters. `null` or blank after trimming clears it to `null`.
- `discoverability`: `public` or `private`.

### Invitation preview

Invitees see `fellowshipDescription` on `GET /api/v1/fellowship-invitations/{token}`. See [fellowship-admission.md](fellowship-admission.md).

## Errors (settings)

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_DISCOVERABILITY` | `discoverability` not `public` or `private` |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller is a Group Leader or Member |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship was dissolved |
| 422 | — | Blank or too long `name`, too long `description`, unknown field |
