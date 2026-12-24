# End-user account deletion: HTTP contract

Contract for deleting your own End-user account, with Fellowship retention and handover rules (ROO-148, parent ROO-122). Persistence notes are in [docs/migrations/roo-148-account-deletion-checklist.md](../migrations/roo-148-account-deletion-checklist.md).

Every route needs a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper.

## Rules

- **Your own account only.** There is no route to delete someone else's End user. This is separate from the admin console's Admin User deletion, which is a recoverable soft delete. End-user deletion removes rows and **cannot be undone**.
- **Confirm first.** As with dissolving a Fellowship, the App confirms with the person before it calls the route. It shows them the impact (below) and the retained-data explanation. The route takes no body and no extra passcode. The bearer token is the authentication.
- **Removed.** Everything personal:
  - Posts, Shares, and Prayer requests they wrote, in every status and every Fellowship (including dissolved ones). Comments, prayers, and reports on them go with them.
  - Their comments and Encouragements on anyone's publication.
  - Their "prayed" actions and gathering RSVPs. RSVP counts drop.
  - Memberships and roles in every Fellowship, care requests and care tracking about them, per-Fellowship notification preferences, applications, and reentry restrictions.
  - Preferences (including Primary Fellowship), Encounter days, streaks, Lesson notes, private Diary entries (`journal.diaries`), Personal prayers, archived ones included, with their whole history (`journal.personal_prayers`, `journal.personal_prayer_events`), Bible bookmarks and highlights, removed ones included (`bible.verse_marks`), push Devices, and stored Notifications.
  - The sign-in credential, with its Google/Apple links and refresh tokens. The same email or provider account can later sign up again as a new, empty End user.
- **Retained.** Community administration records:
  - Announcements and Gatherings (both kinds) they published stay. They keep the **same audience** and visibility, status, pin, arrangement, comments by other people, and other people's RSVPs. Nobody gains or loses access because of the deletion.
  - The author link is removed. These publications return `author: null`. The App shows the localized deleted-account label instead: Traditional Chinese **「此帳號已刪除」**, English "Deleted account". `author` is `null` only for this reason.
  - Administrative and moderation records the person made stay, with their id removed: invitations they issued, applications they decided, care steps they recorded, publications they hid or pinned, and reports they filed. A report keeps its reason and the optional details text, so the platform can still review it; the reporter shows as `null` in the moderation queue.
  - App feedback they sent stays exactly as submitted, images included. It keeps the snapshot of their End user ID and display name, and any contact email they entered ([app-feedback.md](app-feedback.md)).
- **Owners must hand over first.** While the person owns any operating Fellowship, deletion is refused with `409 ACCOUNT_OWNS_FELLOWSHIPS` and nothing changes. For each owned Fellowship, they transfer ownership (`POST /api/v1/fellowships/{id}/ownership-transfer`, see [fellowship-groups.md](fellowship-groups.md)) or dissolve it (`POST /api/v1/fellowships/{id}/dissolution`, see [fellowship-departure.md](fellowship-departure.md)). Admin and Group Leader roles do **not** block. They end with the membership.
- **The last Group Leader may delete.** This is the one exception to the succession rule (`FELLOWSHIP_LAST_GROUP_LEADER`). Their Group stays operating. It is not archived or dissolved. It shows `awaitingGroupLeader: true` until an Owner or Admin appoints a leader. Leaving, removal, transfer, and demotion still refuse to remove a last leader. Owners/Admins get a `group.awaiting_leader` push after the deletion commits ([fellowship-notifications.md](fellowship-notifications.md)).
- **A shared Admin User credential is kept.** If the credential is also an Admin User identity (admin or superuser flag, a bound role, or a password, which only Admin provisioning sets), only the End user and its data are deleted. The credential and its admin sign-in stay. The session that called the route is revoked. App sessions on other devices stop at their next refresh (`POST /api/v1/auth/refresh` answers `401`), and their current access tokens get `401` on every route that needs an End user. Admin console sessions are untouched. Afterwards that credential cannot sign in to the App: sign-in and refresh both refuse a credential with no End user.
- **Signed out.** On success, the access token used for the call is blacklisted. Any later App call with an old token gets `401`. The App should clear its tokens and local account state, and return to the signed-out start.
- **All or nothing.** The deletion is one transaction. It first locks every Fellowship the person belongs to, in a fixed order. It takes the same lock as admission, role changes, ownership transfer, and publishing. So an ownership transfer racing the deletion either lands first, and the deletion is refused, or finds the person gone. It then locks the End user row, so a Fellowship the person is creating at the same moment either exists before the owner check, and the deletion is refused, or fails because the person is gone.

## Routes

### Deletion impact

```
GET /api/v1/users/me/deletion-impact
```

Response `200`:

```json
{
  "canDelete": false,
  "ownedFellowships": [{"id": "0193…", "name": "Northside"}],
  "groupsAwaitingLeader": [{"fellowshipId": "0193…", "fellowshipName": "Northside", "groupId": "0193…", "groupName": "Friday"}],
  "removed": {"posts": 3, "shares": 1, "prayerRequests": 2, "comments": 5},
  "retained": {"announcements": 4, "gatherings": 1}
}
```

- `canDelete` is `false` exactly when `ownedFellowships` is not empty.
- `ownedFellowships`: operating Fellowships the caller owns, by name. Each one must be transferred or dissolved first.
- `groupsAwaitingLeader`: operating Groups where the caller is the only Group Leader. That includes an Owner or Admin who leads a Group. These do not block. Show them so the person can hand over first if they choose.
- `removed` / `retained` count what other people can still read today: not withdrawn, in a Fellowship that was not dissolved. Withdrawn and dissolved-Fellowship content is deleted too, but it is not counted. `retained` is the number of Announcements and Gatherings that will show "此帳號已刪除".

### Delete my account

```
DELETE /api/v1/users/me
```

No body. Response `204`. The token used for the call no longer works.

## Errors

The usual envelope: `{"detail": "…", "error_code": "…"}`. Each one is a state answer, not a network failure.

| Status | `error_code` | When |
| --- | --- | --- |
| 401 | — | Not signed in, or the credential has no End user (for example, already deleted) |
| 409 | `ACCOUNT_OWNS_FELLOWSHIPS` | The caller still owns an operating Fellowship. Read `deletion-impact`, then transfer or dissolve |
| 429 | — | Rate limited |

## Not in this contract

- App journeys: impact screen, handover prompts, deleted-account label, sign-out (ROO-149, rooted_flutter).
- Product copy in rooted-docs, including the older blanket "all cloud data is deleted" statement, which must now mention retained Announcements and Gatherings (ROO-152 docs sync).
