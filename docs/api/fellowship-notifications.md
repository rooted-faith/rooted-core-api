# Fellowship notifications: preferences and push contract

Contract for per-Fellowship notification preferences and the canonical push type/destination contract ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-143). Persistence and the human migration are in [docs/migrations/roo-143-fellowship-notification-preferences-checklist.md](../migrations/roo-143-fellowship-notification-preferences-checklist.md). The code source of truth is `portal/domain/fellowship/notifications.py`.

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper.

**Event delivery is not live yet.** This ticket stores preferences and fixes the contract. Sending pushes when events happen is a later integration ticket.

## Rules

- **One End user, one Fellowship.** Preferences belong to that pair. Changing them in one Fellowship never changes another Fellowship, and never changes another member's.
- **Separate from the phone.** Preferences never read or change OS push permission, the Device row, or the device-local daily devotional reminder (`Preferences.reminder_enabled` / `reminder_time`). The App asks for OS permission on its own.
- **Everything starts on.** A member who never changed anything has every category enabled and push not paused. No row is stored until the first change.
- **Categories follow the current role.**

  | Category | Covers | Who sees it |
  | --- | --- | --- |
  | `announcements` | New Announcements and new One-time gatherings/activities | Everyone |
  | `schedule_changes` | Gathering schedule changes and cancellations | Everyone |
  | `comments` | Comments on my publications | Everyone |
  | `prayers` | Prayers for my Prayer requests | Everyone |
  | `group_and_role_changes` | My Group assignment and role changes | Everyone |
  | `applications` | New membership applications | Owners, Admins |
  | `awaiting_group_leader` | A Group left without a Group Leader | Owners, Admins |
  | `care_requests` | Care requests | Owners, Admins, anyone currently leading a Group |

  Adding a category later needs a new column and a migration.

  Categories come back in this order. A category the role does not receive is left out of the response. Its stored value is kept: a Group Leader who steps down and is later reappointed gets their earlier choice back.
- **Comments and prayers are separate switches.**
- **Pause all push.** `paused: true` stops every push from this Fellowship. It keeps each category's switch, and it never limits what the member may read or do in the App.
- **Ordinary Posts and Shares never push.** No category exists for them.
- **No inbox.** There is no notification list and no read/unread state. A notification is a push that opens a screen.
- **Membership-bound.** Leaving or being removed ends the preferences with the membership. Rejoining starts from the defaults.
- **Concurrency.** Changes lock the Fellowship first, the same lock other membership writes take. Repeating a change writes nothing new.

## Errors

| Status | `errorCode` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_NOTIFICATION_CATEGORY` | A category name is not in the table above |
| 422 | — | The body has a field other than `paused` and `categories` (for example `{"comments": false}` at the top level) |
| 403 | `FELLOWSHIP_NOT_MEMBER` | The caller is not a current member of this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | The caller's role does not receive that category (for example a Member sending `applications`) |
| 404 | `FELLOWSHIP_NOT_FOUND` | Update for a Fellowship that does not exist or was dissolved |

An invalid request leaves every switch unchanged.

## Read my preferences

`GET /api/v1/fellowships/{fellowship_id}/notification-preferences`

```json
{
  "fellowshipId": "0193…",
  "paused": false,
  "categories": [
    { "category": "announcements", "enabled": true },
    { "category": "schedule_changes", "enabled": true },
    { "category": "comments", "enabled": true },
    { "category": "prayers", "enabled": true },
    { "category": "group_and_role_changes", "enabled": true }
  ]
}
```

An Owner or Admin also gets `applications`, `awaiting_group_leader`, and `care_requests`; a Group Leader also gets `care_requests`.

## Change my preferences

`PATCH /api/v1/fellowships/{fellowship_id}/notification-preferences`

Send only what changes. Omitted fields keep their value. An empty body changes nothing.

```json
{ "paused": true, "categories": { "comments": false } }
```

Response: the full preferences, as in **Read my preferences**.

## Push contract (for the delivery ticket and the App)

### Who gets what

Delivery resolves recipients from current state after the change commits, then applies this gate per recipient: the recipient is a current member, `paused` is false, their current role receives the category, and the category is enabled. OS permission and active Devices are checked separately.

| `type` | Category | Recipients | Opens (`destination`) |
| --- | --- | --- | --- |
| `application.submitted` | `applications` | Owners and Admins | `applications` |
| `application.decided` | — (not gated) | The applicant | `fellowship` |
| `member.group_changed` | `group_and_role_changes` | The member who moved | `fellowship` |
| `member.role_changed` | `group_and_role_changes` | The member whose role changed | `fellowship` |
| `group.awaiting_leader` | `awaiting_group_leader` | Owners and Admins | `group` |
| `announcement.published` | `announcements` | The Announcement's audience | `publication` |
| `gathering.published` | `announcements` | The One-time gathering's audience | `gathering` |
| `gathering.schedule_changed` | `schedule_changes` | The gathering's audience | `gathering` |
| `gathering.cancelled` | `schedule_changes` | The gathering's audience | `gathering` |
| `comment.created` | `comments` | The publication's author | `publication` |
| `prayer.received` | `prayers` | The Prayer request's author | `publication` |
| `care.requested` | `care_requests` | The requester's Group Leaders; Owners and Admins when the requester has no Group | `care_records` |

- `application.decided` is the only type not gated. The applicant had no membership, so no preferences, when they applied. A rejected applicant still has none. An approved applicant's membership is brand new, so it would hold the defaults anyway (everything on, not paused).
- `group.awaiting_leader` is sent when account deletion (ROO-148) leaves a Group without a leader.
- `gathering.published` is for One-time gatherings/activities only. A new Regular gathering, a Post, or a Share sends nothing.
- Nobody is notified about their own action (for example their own comment).

### Push data

FCM data values are strings. Every push carries `type`, `fellowshipId`, and `destination`, plus only the ids that destination needs:

| `destination` | Extra keys |
| --- | --- |
| `fellowship` | — |
| `applications` | — |
| `group` | `groupId` |
| `publication` | `publicationId` |
| `gathering` | `publicationId`, optional `occurrenceDate` (`YYYY-MM-DD`, for one Regular-gathering occurrence) |
| `care_records` | — |

```json
{ "type": "gathering.cancelled", "fellowshipId": "0193…", "destination": "gathering", "publicationId": "0194…", "occurrenceDate": "2026-12-06" }
```

- **Ids only.** No names, titles, bodies, or care details in the data.
- **Care is generic.** `care.requested` carries no requester id, and its title/body must not say who asked or why. The manager opens the care list, where access is checked again.
- **Access is rechecked on open.** The App loads the destination through the normal routes. If the person has left, lost a role, or the item was withdrawn or hidden, the App shows the usual not-accessible state.
- **Stored Notification.** The delivery ticket stores the `type` value as `push.notification.category`.

## Out of scope

- Sending pushes (later integration ticket), localized copy, and retry rules for gateway failures
- A notification inbox, read/unread state, and per-Post/Share pushes
- OS permission prompts and the daily devotional reminder (App-side)
