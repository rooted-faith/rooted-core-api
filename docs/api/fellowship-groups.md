# Fellowship Groups and roles: HTTP contract

Contract for Member and Group lists, Group creation, assignment, transfer, and archive, Fellowship roles, and ownership transfer ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-127, ROO-129). Leaving, removal, reentry restrictions, and dissolution are in [fellowship-departure.md](fellowship-departure.md). The Flutter Member and Group pages (ROO-128) and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-127-fellowship-groups-checklist.md](../migrations/roo-127-fellowship-groups-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case. `userId` is always the End user id (`app.user.id`), the same id that admission applications return.

## Rules

- **Roles.** A Fellowship has one `owner`. `admin`, `group_leader`, and `member` may be plural. Roles come only from the server. Nobody can grant a role to themselves, and no request carries the caller's role.
- **One Group per person.** Each member belongs to at most one Group in a Fellowship. A member with no Group is an **Unassigned Member**. That is a normal state: every admission starts there.
- **Group Leader responsibility.** A `group_leader` always belongs to a Group. An `owner` or `admin` does not need a Group. If an Owner or Admin is in a Group, they also lead it: `isGroupLeader: true` while `role` stays `owner`/`admin`.
- **Visibility.** Any member of the Fellowship can read the Member list, the Group list, and Group details. Owners and Admins see every Group without joining any. Filters only narrow this view. An id from another Fellowship never matches. **Planned (ROO-190):** Group Leaders and Members will see only their own Group, and Unassigned Members none. See [fellowship-prototype-gaps.md](fellowship-prototype-gaps.md#directory-visibility-roo-190).
- **Who may change what.**

  | Operation | Owner | Admin | Group Leader | Member |
  | --- | --- | --- | --- | --- |
  | Read Member list, Group list, Group detail | Yes | Yes | Yes | Yes |
  | Create Group, assign Unassigned Member, transfer member, archive Group, appoint/remove Group Leader | Yes | Yes | No | No |
  | Appoint/remove Admin | Yes | No | No | No |
  | Transfer ownership | Yes | No | No | No |

- **Group capacity** is the system setting `fellowship.max_group_members` (default 15). It counts everyone in the Group, including Owners/Admins who joined it. It is checked when a person is placed in or transferred into the Group.
- **Every operating Group has a Group Leader.** A Group is created together with its first Group Leader. A role change, transfer, departure, or removal that would leave an operating Group with no leader is refused with `FELLOWSHIP_LAST_GROUP_LEADER`: appoint another leader first, or archive the Group. (Account deletion is the one exception ([account-deletion.md](account-deletion.md)). It leaves the Group `awaitingGroupLeader: true`.)
- **The sole Owner changes only by transfer.** The role route never changes the Owner. Transfer makes the new person `owner` and the old Owner `admin`. Group affiliations do not move.
- **Concurrency.** Every change locks the Fellowship first, the same lock admission uses. Concurrent requests cannot overfill a Group, put one person in two Groups, remove the last leader twice, create two Owners, or place someone in a Group that is being archived.
- **Archived Groups are read-only.** An archived Group keeps its id, name, and publications. It never comes back and is never reused for a new Group. It accepts no members, publications, comments, or prayer actions. Owners/Admins may still read its history ([fellowship-publications.md](fellowship-publications.md)).

## Shapes

**Member**:

```json
{
  "userId": "0193…",
  "displayName": "Lydia",
  "role": "group_leader",
  "groupId": "0193…",
  "groupName": "Young adults",
  "isGroupLeader": true,
  "joinedAt": "2026-11-28T12:00:00Z"
}
```

`groupId` and `groupName` are `null` for an Unassigned Member. `displayName` may be `null`.

**Group**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "name": "Young adults",
  "status": "active",
  "memberCount": 6,
  "maxMembers": 15,
  "leaders": [{"userId": "0193…", "displayName": "Lydia"}],
  "awaitingGroupLeader": false,
  "createdAt": "2026-11-28T12:00:00Z"
}
```

`status` is `active` or `archived`. **Group detail** is a Group plus `"members": [Member, …]`.

## Member routes

### List members

```
GET /api/v1/fellowships/{fellowshipId}/members?name=mar&role=group_leader&group_id=…&unassigned=true
```

All filters are optional and combine with AND:

- `name`: case-insensitive part of the display name.
- `role`: `owner`, `admin`, `member`, or `group_leader`. `group_leader` means **anyone leading a Group**, so it includes Owners/Admins who are in a Group.
- `group_id`: members of that Group.
- `unassigned`: `true` = no Group, `false` = in a Group.

Response `200`: `{"items": [Member, …]}`, ordered Owner, Admins, Group Leaders, Members, then by name. The list is not paginated: a Fellowship holds at most `fellowship.max_active_members` (50) people.

### Change another member's role

```
PUT /api/v1/fellowships/{fellowshipId}/members/{userId}/role
{"role": "group_leader"}
```

`role` is `admin`, `group_leader`, or `member`. Response `200`: the updated **Member**. Sending the current role changes nothing and returns `200`.

- Only the Owner may set `admin`, or change someone who is `admin`. Removing an Admin who is in a Group: send `group_leader` to keep them leading it, or `member` if the Group has another leader.
- `group_leader` needs the person to be in a Group.
- A change that removes the last leader of their Group is refused.

### Transfer ownership

```
POST /api/v1/fellowships/{fellowshipId}/ownership-transfer
{"new_owner_user_id": "0193…"}
```

Owner only. The new Owner must be another member of this Fellowship. Response `200`:

```json
{"previousOwner": Member, "owner": Member}
```

`previousOwner.role` is `admin`.

## Group routes

### List groups

```
GET /api/v1/fellowships/{fellowshipId}/groups?name=youth&status=active
```

`status`: `active` (default), `archived`, or `all`. `name`: case-insensitive part of the Group name. Response `200`: `{"items": [Group, …]}`, oldest first.

### Create group

```
POST /api/v1/fellowships/{fellowshipId}/groups
{"name": "Young adults", "leader_user_id": "0193…"}
```

Owner/Admin only. `name` is 1–100 characters and is trimmed. Names do not need to be unique: reorganization may create a new Group before the old one is archived. `leader_user_id` must be an Unassigned Member of this Fellowship. It may be the caller. A `member` leader becomes `group_leader`. An `owner`/`admin` leader keeps their role and leads the Group. Response `200`: **Group detail**.

### Get group

```
GET /api/v1/fellowships/{fellowshipId}/groups/{groupId}
```

Response `200`: **Group detail**.

### Assign a member

```
POST /api/v1/fellowships/{fellowshipId}/groups/{groupId}/members
{"user_id": "0193…"}
```

Owner/Admin only. Places an Unassigned Member, possibly the caller, in an operating Group. Their role does not change. An Owner/Admin may also place another unassigned Owner/Admin, who then leads that Group (product decision, 2026-11-28). Response `200`: the updated **Member**. Assigning someone to the Group they are already in returns `200` and changes nothing.

### Transfer a member

```
PUT /api/v1/fellowships/{fellowshipId}/members/{userId}/group
{"group_id": "0193…"}
```

Owner/Admin only. Moves a member, possibly the caller, to another operating Group of this Fellowship. `{"group_id": null}` takes them out of their Group and makes them an Unassigned Member. Response `200`: the updated **Member**. Sending their current Group (or `null` for someone unassigned) returns `200` and changes nothing.

- Publications stay with the Group they were addressed to. The person gains the new Group's history and loses the old Group's restricted content.
- A `group_leader` arrives as `member`. Leading the new Group is a separate appointment through the role route (product decision, 2026-11-28).
- An `owner`/`admin` keeps their role and leads the Group they move into.
- Refused with `FELLOWSHIP_LAST_GROUP_LEADER` if they are the last leader of their operating Group.

### Archive a group

```
POST /api/v1/fellowships/{fellowshipId}/groups/{groupId}/archive
```

Owner/Admin only. No body. Response `200`: **Group detail** with `"status": "archived"` and no members. Archiving an archived Group returns `200` and changes nothing.

Reorganization is: create the new Groups, move people into them, then archive the old Group. Anyone still in the Group when it is archived becomes an Unassigned Member: a `group_leader` becomes `member`, an `owner`/`admin` keeps their role (product decision, 2026-11-28). Archiving is the authorized way an operating Group stops needing a leader, so the last-leader rule does not block it.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_ROLE` | Unknown `role` filter, or a role change to anything but `admin`, `group_leader`, `member` (including `owner`) |
| 400 | `FELLOWSHIP_INVALID_GROUP_STATUS` | Unknown `status` filter |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller's role may not do this (see the table above) |
| 403 | `FELLOWSHIP_SELF_ROLE_CHANGE` | Caller targets their own role, or transfers ownership to themselves |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists (mutations) |
| 404 | `FELLOWSHIP_MEMBER_NOT_FOUND` | `userId` / `leader_user_id` / `new_owner_user_id` is not a member of this Fellowship |
| 404 | `FELLOWSHIP_GROUP_NOT_FOUND` | `groupId` is not a Group of this Fellowship |
| 409 | `FELLOWSHIP_GROUP_FULL` | Assigning or transferring would pass the Group capacity |
| 409 | `FELLOWSHIP_GROUP_ARCHIVED` | Assigning or transferring into an archived Group |
| 409 | `FELLOWSHIP_MEMBER_ALREADY_GROUPED` | Assigning someone who already belongs to another Group: use **Transfer a member** |
| 409 | `FELLOWSHIP_GROUP_REQUIRED` | `group_leader` for someone with no Group |
| 409 | `FELLOWSHIP_LAST_GROUP_LEADER` | The change or transfer would leave their operating Group with no leader |
| 409 | `FELLOWSHIP_SOLE_OWNER` | Role change aimed at the Owner; use ownership transfer |

## Not in this contract

- Leaving, removal, reentry restrictions, and dissolution: [fellowship-departure.md](fellowship-departure.md).
- Content reads and writes in Groups (ROO-131). They use `portal/domain/fellowship/policies.py`, described in [fellowship-departure.md](fellowship-departure.md#for-content-authorization).
- Account deletion and the Awaiting Group Leader state it creates: [account-deletion.md](account-deletion.md).
- Notifications for Group assignments and role changes: [fellowship-notifications.md](fellowship-notifications.md).
