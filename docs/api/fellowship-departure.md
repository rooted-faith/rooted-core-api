# Fellowship departure, removal, reentry, and dissolution: HTTP contract

Contract for leaving a Fellowship, removing members, lifting reentry restrictions, and dissolving a Fellowship ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-129). Group transfer and archive are in [fellowship-groups.md](fellowship-groups.md). Persistence notes are in [docs/migrations/roo-129-fellowship-lifecycle-checklist.md](../migrations/roo-129-fellowship-lifecycle-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. `userId` is the End user id (`app.user.id`).

## Rules

- **Who may do what.**

  | Operation | Owner | Admin | Group Leader | Member |
  | --- | --- | --- | --- | --- |
  | Leave | After transfer only | Yes | Yes | Yes |
  | Remove a Group Leader or Member | Yes | Yes | No | No |
  | Remove an Admin | Yes | No | No | No |
  | List and lift reentry restrictions | Yes | Yes | No | No |
  | Dissolve the Fellowship | Yes | No | No | No |

- **Nobody removes the Owner.** The Owner leaves only after transferring ownership, or ends the Fellowship by dissolving it.
- **Succession.** Leaving or removal that would leave an operating Group with no Group Leader is refused with `FELLOWSHIP_LAST_GROUP_LEADER`. Appoint another leader or archive the Group first. Account deletion is a separate exception ([account-deletion.md](account-deletion.md)).
- **Leaving ends all access.** A person who leaves or is removed loses every Fellowship read and write at once, including their own earlier publications. Public content stays governed by its own public visibility.
- **Voluntary departure** creates no restriction. The person may rejoin through any valid invitation, following its direct/approval policy.
- **Removal** creates a reentry restriction. Every invitation refuses that person (`FELLOWSHIP_REENTRY_RESTRICTED`; the invitation preview shows `viewerState: "reentry_restricted"`) until an Owner/Admin lifts it. Lifting does not readmit them: they still join through an invitation.
- **Rejoining always starts as an Unassigned `member`.** No old role or Group comes back.
- **Primary Fellowship.** Leaving, removal, and dissolution clear the person's Primary Fellowship if it pointed at this Fellowship. `GET /api/v1/fellowships` then returns `primaryFellowshipId: null` and the App should ask them to choose again.
- **Concurrency.** Every change locks the Fellowship first, like admission and Group administration.

## Routes

### Leave

```
POST /api/v1/fellowships/{fellowshipId}/leave
```

Response `204`.

### Remove a member

```
DELETE /api/v1/fellowships/{fellowshipId}/members/{userId}
```

Owner/Admin. Response `204`. A reentry restriction is created for that person.

### List reentry restrictions

```
GET /api/v1/fellowships/{fellowshipId}/reentry-restrictions
```

Owner/Admin. Active restrictions only, oldest first. Response `200`:

```json
{
  "items": [
    {"userId": "0193…", "displayName": "Mark", "restrictedAt": "2026-11-28T12:00:00Z", "restrictedByUserId": "0193…"}
  ]
}
```

`displayName` and `restrictedByUserId` may be `null`.

### Lift a reentry restriction

```
DELETE /api/v1/fellowships/{fellowshipId}/reentry-restrictions/{userId}
```

Owner/Admin. Response `204`. No active restriction for that person gives `404 FELLOWSHIP_REENTRY_RESTRICTION_NOT_FOUND`.

### Dissolve the Fellowship

```
POST /api/v1/fellowships/{fellowshipId}/dissolution
```

Owner only. No body. The App must confirm with the Owner first: this cannot be undone through the API. Response `204`. Afterwards:

- every membership has ended, and the Fellowship disappears from everyone's `GET /api/v1/fellowships`;
- its invitations resolve as `404 FELLOWSHIP_INVITATION_NOT_FOUND`;
- its pending applications are `cancelled`;
- any Primary Fellowship pointing at it is cleared;
- any later request for it gives `404 FELLOWSHIP_NOT_FOUND` (mutations) or `403 FELLOWSHIP_NOT_MEMBER` (reads).

## Errors

The usual envelope: `{"detail": "…", "error_code": "…"}`. Each one is a state answer, not a network failure.

| Status | `error_code` | When |
| --- | --- | --- |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller's role may not do this (see the table above) |
| 403 | `FELLOWSHIP_SELF_REMOVAL` | Caller tried to remove themselves: use **Leave** |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists |
| 404 | `FELLOWSHIP_MEMBER_NOT_FOUND` | `userId` is not a member of this Fellowship |
| 404 | `FELLOWSHIP_REENTRY_RESTRICTION_NOT_FOUND` | No active restriction for `userId` in this Fellowship |
| 409 | `FELLOWSHIP_SOLE_OWNER` | The Owner tried to leave, or someone tried to remove the Owner |
| 409 | `FELLOWSHIP_LAST_GROUP_LEADER` | Leaving or removal would leave an operating Group with no leader |

## For content authorization

Content routes (ROO-131 onwards) decide Group access with `portal/domain/fellowship/policies.py`, over the caller's current membership (`FellowshipMember`, or `None` after departure) and the target `FellowshipGroup`:

- `can_read_group_content`: Owners/Admins read every Group of their Fellowship, archived ones included. Group Leaders and Members read only their current Group while it operates.
- `can_interact_in_group`: publishing, comments, and prayer actions need an operating Group as well. An archived Group is read-only for everyone.

The author's own-publication path after a Group transfer (view and withdraw, no edit) is a content rule and belongs with publications. It ends when the membership ends.

## Not in this contract

- Account deletion and the Awaiting Group Leader exception: [account-deletion.md](account-deletion.md).
- Notifications for removal, transfer, or dissolution (ROO-143).
