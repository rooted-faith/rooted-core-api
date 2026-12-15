# Fellowship notifications: preferences and push contract

Contract for per-Fellowship notification preferences and the canonical push type/destination contract ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-143). Persistence and the human migration are in [docs/migrations/roo-143-fellowship-notification-preferences-checklist.md](../migrations/roo-143-fellowship-notification-preferences-checklist.md). The code source of truth is `portal/domain/fellowship/notifications.py`.

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper.

**Delivery is live (ROO-150).** The events below push after their change commits. See [Delivery](#delivery) for timing, copy, and failure rules.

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

| Status | `error_code` | When |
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
| `application.decided` | — (not gated) | The applicant | Approved: `fellowship`. Rejected: `my_applications` |
| `member.group_changed` | `group_and_role_changes` | The member who moved | `fellowship` |
| `member.role_changed` | `group_and_role_changes` | The member whose role changed | `fellowship` |
| `group.awaiting_leader` | `awaiting_group_leader` | Owners and Admins | `group` |
| `announcement.published` | `announcements` | The Announcement's audience | `publication` |
| `gathering.published` | `announcements` | The One-time gathering's audience | `gathering` |
| `gathering.schedule_changed` | `schedule_changes` | The gathering's audience | `gathering` |
| `gathering.cancelled` | `schedule_changes` | The gathering's audience | `gathering` |
| `comment.created` | `comments` | The publication's author | `publication` |
| `prayer.received` | `prayers` | The Prayer request's author | `publication` |
| `care.requested` | `care_requests` | The requester's other Group Leaders; Owners and Admins when there are none (no Group, or the requester leads it alone) | `care_records` |

- `application.decided` is the only type not gated. The applicant had no membership, so no preferences, when they applied. A rejected applicant still has none. An approved applicant's membership is brand new, so it would hold the defaults anyway (everything on, not paused).
- `group.awaiting_leader` is sent when account deletion (ROO-148) leaves a Group without a leader.
- `gathering.published` is for One-time gatherings/activities only. A new Regular gathering, a Post, or a Share sends nothing.
- Nobody is notified about their own action (for example their own comment).
- **Audience** means the people the content is addressed to. Fellowship-wide content reaches every current member. Group-addressed content reaches only current members of those operating Groups. Owners and Admins can read every Group's content, but they get the push only when they belong to an addressed Group.

### Push data

FCM data values are strings. Every push carries `type`, `fellowshipId`, and `destination`, plus only the ids that destination needs:

| `destination` | Extra keys |
| --- | --- |
| `fellowship` | — |
| `applications` | — (Owners and Admins: applications to review) |
| `my_applications` | `applicationId` (the applicant's own rejected attempt) |
| `group` | `groupId` |
| `publication` | `publicationId` |
| `gathering` | `publicationId`, optional `occurrenceDate` (`YYYY-MM-DD`, for one Regular-gathering occurrence) |
| `care_records` | — |

```json
{ "type": "gathering.cancelled", "fellowshipId": "0193…", "destination": "gathering", "publicationId": "0194…", "occurrenceDate": "2026-12-06" }
```

- **Ids only.** No names, titles, bodies, or care details in the data.
- **Care is generic.** `care.requested` carries no requester id, and its title/body must not say who asked or why. The manager opens the care list, where access is checked again.
- **Access is rechecked on open.** The App loads the destination through the normal routes. If the person has left, lost a role, or the item was withdrawn or hidden, the App shows the usual not-accessible state. Application decisions have their own rules: [Opening an application decision](#opening-an-application-decision).
- **Unknown destinations.** A new `destination` may appear later. An App that does not know one opens the Fellowship as `fellowship` does.
- **Stored Notification.** The delivery ticket stores the `type` value as `push.notification.category`.

### Opening an application decision

**ROO-326.** A decision push can be opened long after it was sent. It says which Fellowship, and for a rejected application which attempt, the decision was about. It never says what is true now.

```json
{ "type": "application.decided", "fellowshipId": "0193…", "destination": "fellowship" }
{ "type": "application.decided", "fellowshipId": "0193…", "destination": "my_applications", "applicationId": "0195…" }
```

The first is an approval, the second a rejection. `destination` only picks the screen to fall back to. It is not proof that the outcome still holds.

**Resolve it with two reads, in this order:**

1. `GET /api/v1/fellowship-applications` ([My applications](fellowship-admission.md#my-applications-applicant))
2. `GET /api/v1/fellowships`

Read applications first. Approval moves a Fellowship from the first list to the second, so in this order an approval that lands between the reads is still seen. In the other order it could be missing from both. If either read fails, show a failure, not "nothing here".

Then match on `fellowshipId`. The first row that fits wins, whatever the push said:

| Current state | Open |
| --- | --- |
| In `GET /fellowships` | That Fellowship |
| In `GET /fellowship-applications` | Applied, at that item, with that item's `status` |
| In neither, `destination` is `my_applications` | Applied, with nothing highlighted |
| In neither, `destination` is `fellowship` | The usual not-accessible state |

"In neither" has no reason attached: the server does not tell a dismissed result from a withdrawn application, an ended membership, or a dissolved Fellowship. Two results of that are intended:

- A rejection push opens Applied even when the Fellowship was dissolved. Applied lists only the caller's own current items, so nothing protected shows.
- A rejection push sent before ROO-326 whose result was dismissed opens the not-accessible state, as it did before, because that push does not say it was a rejection.

What that gives for each case:

| Since the decision, the applicant… | Result |
| --- | --- |
| Did nothing | Approved: the Fellowship. Rejected: the rejected result |
| Applied again | The new `pending` attempt, or its newer result |
| Dismissed the result | In neither list; it stays dismissed |
| Withdrew a newer application | In neither list; the older rejection does not come back |
| Was admitted, by approval or a direct invitation | The Fellowship |
| Left or was removed | In neither list, until they apply again |
| Any of these, then the Fellowship was dissolved | In neither list |

- **`applicationId` is the attempt the push was about.** When the matching item has a different `id`, the push is about an older attempt: show the item, not the push's outcome. Never look up or rebuild a result from `applicationId` alone.
- **Only the signed-in person's data.** Both reads answer for the caller. A push opened under another account finds nothing that belongs to the recipient.

**Compatibility.**

| Push | App | Result |
| --- | --- | --- |
| Sent before ROO-326: always `destination: "fellowship"`, no `applicationId`, for both outcomes | New | The same two reads. `fellowshipId` is enough. In neither list, the outcome is unknown, so the not-accessible state is shown |
| Rejected, sent after ROO-326 | Old (does not know `my_applications`) | Falls back to `fellowship`, exactly as a rejection push opened before |
| Approved, sent after ROO-326 | Any | Unchanged data |

The schema does not change, so there is no migration, and the server can be deployed before the App.

## Delivery

Code: `portal/application/fellowship/fellowship_notification_dispatcher.py` (who and what), `notification_copy.py` (wording), and the post-commit queue in `CoreRequestMiddleware`.

### What sends each type

| `type` | Sent when | Not sent when |
| --- | --- | --- |
| `application.submitted` | Someone joins through an approval invitation | They join directly |
| `application.decided` | An Owner/Admin approves or declines | The decision is retried (it is refused with `FELLOWSHIP_APPLICATION_NOT_PENDING`); the applicant withdraws or dismisses |
| `member.group_changed` | A member is assigned, moved, or taken out of a Group, or released by a Group archive; a manager leading a new Group | The member is already in that Group |
| `member.role_changed` | A role changes, including a new Group's first leader and the new Owner after a transfer | The role is already that role |
| `group.awaiting_leader` | Account deletion leaves an operating Group without a Group Leader | A leader was appointed, or the Group archived, before delivery |
| `announcement.published` | An Announcement is published | — |
| `gathering.published` | A One-time gathering/activity is published | A Regular gathering, Post, Share, or Prayer request is published |
| `gathering.schedule_changed` | A One-time gathering's time, place, or link changes; one Regular occurrence is rescheduled, updated, or restored (`occurrenceDate` set); a dated rule change (no `occurrenceDate`) | Only the title or text changes; the same occurrence change is repeated |
| `gathering.cancelled` | One Regular occurrence is cancelled (`occurrenceDate` set) | The same cancellation is repeated |
| `comment.created` | Someone else comments | The author comments on their own publication |
| `prayer.received` | Someone prays for the first time | They already prayed (the repeat changes nothing) |
| `care.requested` | A member opens a care request | They already have an open request (the retry returns it) |

Withdrawing or hiding content sends nothing.

### Timing

- **After commit only.** A service queues the event during the request. The request middleware starts delivery only after the commit succeeded and only for a 2xx/3xx response. A refused or rolled-back request sends nothing.
- **Current state.** Delivery runs on its own transaction after the response. It reads members, roles, Groups, the publication, and preferences then. Someone who left, was removed, or lost the role in between gets nothing. Hidden or withdrawn content notifies nobody.
- **Never a false failure.** The response does not wait for delivery. A gateway error is recorded as a failed `NotificationDelivery` per Device and logged. A failure for one recipient does not stop the others.
- **No duplicates on retry.** Every type above is sent only when its request changed something. Retrying a request that already succeeded changes nothing and sends nothing.
- **Devices.** Delivery uses the push service: one Notification row per recipient (category = the `type`), one send per Device locale, and a Device whose token is unregistered is deactivated.

### Copy

The title is the Fellowship's name. The body is fixed per type. No names, titles, bodies, or care details appear. `care.requested` uses a fixed title too, with no Fellowship name.

| Locale (Device) | Used for |
| --- | --- |
| `en` | `en` Devices and any other or unknown locale |
| `zh-Hant` | `zh-Hant` Devices |
| `zh-Hans` | `zh-Hans` Devices |

## Out of scope

- A notification inbox, read/unread state, and per-Post/Share pushes
- OS permission prompts and the daily devotional reminder (App-side)
