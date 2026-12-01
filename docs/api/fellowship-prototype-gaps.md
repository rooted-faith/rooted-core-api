# Fellowship prototype gaps: planned HTTP contract

Agreed contract for the Fellowship features that the canonical prototype needs and the completed baseline does not serve yet (ROO-189, from the ROO-122 prototype-gap follow-up of 2026-11-30). The backend tickets ROO-190 to ROO-196 implement it. The client tickets ROO-197, ROO-198, and ROO-200 build against the [fixtures](#fixtures) now, without waiting for the backend. ROO-199 syncs this page to `rooted-docs`.

**Most of this page is planned, not live.** Each section says what the API serves today and what changes. When a ticket ships, it:

1. moves its section into the owning contract page ([fellowship-groups.md](fellowship-groups.md), [fellowship-admission.md](fellowship-admission.md), [fellowship-publications.md](fellowship-publications.md), [fellowship-care.md](fellowship-care.md), [fellowship-reports.md](fellowship-reports.md)) and removes that page's **Planned** note,
2. marks its fixture cases `implemented`,
3. moves any new error code from `PLANNED_ERROR_CODES` in the fixture test into `FellowshipErrorCode`,
4. deletes its section here.

Every rule from the existing pages still holds: signed-in End user (`Authorization: Bearer …`), snake_case requests, camelCase responses, no `data` wrapper, the pagination shape `{items, page, pageSize, total, totalPages}`, and the error envelope `{"detail": "…", "error_code": "…"}`. Every refusal is a deliberate state answer. The App shows it, not an empty or retry screen.

**Every planned change is additive.** No field is removed or renamed. Today's clients keep working, and a fake repository that returns the planned shape also satisfies today's parsers.

## Status

| Gap | Ticket | Today | Planned |
| --- | --- | --- | --- |
| [Directory visibility](#directory-visibility-roo-190) | [ROO-190](https://linear.app/jayhsia/issue/ROO-190) | Every member reads every Member, Group, and Group detail | Group Leaders and Members see their own Group only. Unassigned Members see none. New `visibleScope` |
| [Fellowship settings and description](#fellowship-settings-and-description-roo-191) | [ROO-191](https://linear.app/jayhsia/issue/ROO-191) | Name and discoverability set at creation only. No description | `PATCH /fellowships/{id}`. `description` on the Fellowship and on the invitation preview |
| [Invitation names](#invitation-names-roo-192) | [ROO-192](https://linear.app/jayhsia/issue/ROO-192) | Invitations have no name | Required `name` on issue. Returned on issue, list, and revoke |
| [Publication filters](#publication-scope-group-and-own-filters-roo-193) | [ROO-193](https://linear.app/jayhsia/issue/ROO-193) | `kind`, `pinned`, `gathering_schedule` | Adds `scope`, `group_id`, `own`, applied before paging and counting |
| [Clear care tracking](#clear-care-tracking-roo-194) | [ROO-194](https://linear.app/jayhsia/issue/ROO-194) | Tracking can move between states, never back to none | `DELETE …/care/members/{userId}/tracking` |
| [Homepage metadata](#homepage-metadata-roo-195) | [ROO-195](https://linear.app/jayhsia/issue/ROO-195) | Fellowship has no counts or capacity | `activeMemberCount`, `operatingGroupCount`, `capacity`, `myGroup` on every Fellowship object |
| [Privacy report reason](#privacy-disclosure-report-reason-roo-196) | [ROO-196](https://linear.app/jayhsia/issue/ROO-196) | Six reasons | Adds `privacy_disclosure` |
| Occurrence paging | [ROO-185](https://linear.app/jayhsia/issue/ROO-185) | `from`/`to` date range | Owned by ROO-185, not repeated here. See [below](#occurrence-paging-roo-185) |

## Role matrix

| Operation | Owner | Admin | Group Leader | Member | Unassigned Member |
| --- | --- | --- | --- | --- | --- |
| Read Member and Group directory | Whole Fellowship | Whole Fellowship | Own Group | Own Group | Nothing |
| Read Fellowship, description, counts, capacity, own Group summary | Yes | Yes | Yes | Yes | Yes |
| Change name, description, discoverability | Yes | Yes | No | No | No |
| Name an invitation | Yes | Yes | No | No | No |
| Filter publications by scope, Group, own | Within what they read | Within what they read | Within what they read | Within what they read | Within what they read |
| Clear care tracking | Whole Fellowship, not self | Whole Fellowship, not self | Members of the Group they lead, not self | No | No |
| Report with `privacy_disclosure` | Any publication they read, except their own | Same | Same | Same | Same |

"Unassigned Member" means a `member` with no Group. An Owner or Admin with no Group keeps the whole-Fellowship column. A Group Leader always has a Group. Roles and Group come from the server on every call. A transfer, role change, archive, departure, or removal applies to the next request.

## Directory visibility (ROO-190)

Routes stay the same: `GET …/members`, `GET …/groups`, `GET …/groups/{groupId}` ([fellowship-groups.md](fellowship-groups.md)). What they return changes.

- **Owners and Admins** read every member and every Group, archived ones included. No change.
- **Group Leaders and Members** read only their current operating Group: its members (including any Owner or Admin in it) and that one Group.
- **Unassigned Members** read no directory entries. Both lists answer `200` with `items: []`.
- **The directory is separate from content and care.** It does not change who reads a publication, who publishes where, or who manages care.

**Lists.** Both list responses add `visibleScope`:

```json
{"items": [Member, …], "visibleScope": "group"}
```

| `visibleScope` | Meaning | App |
| --- | --- | --- |
| `fellowship` | Owner or Admin: the whole Fellowship | Normal list |
| `group` | Only the caller's Group | Say the list shows your Group |
| `none` | Unassigned: no entries | "Not in a Group yet" state, not an error and not "no members" |

**Filters only narrow.** The server first limits the list to the caller's scope, then applies the filters. A filter outside the scope answers `200` with an empty list, never `403` and never more rows:

- `group_id` of another Group, or of a Group in another Fellowship: empty.
- `unassigned=true` for a Group-scoped caller: empty.
- `status=archived` for a Group-scoped caller: empty (their Group is operating, or they would be unassigned).
- `role`, `name`: as today, inside the scope.

The list is never a member count. Use [homepage metadata](#homepage-metadata-roo-195).

**Group detail.**

| Target | Owner/Admin | Leader/Member of that Group | Anyone else in the Fellowship |
| --- | --- | --- | --- |
| Operating Group | `200` | `200` | `403 FELLOWSHIP_PERMISSION_DENIED` |
| Archived Group | `200` | (nobody is in it) | `403 FELLOWSHIP_PERMISSION_DENIED` |
| Not a Group of this Fellowship | `404 FELLOWSHIP_GROUP_NOT_FOUND` | same | same |

The `403` reveals only that the Group exists. Its name already appears in publication audiences, and its members never appear. After a transfer, the old Group's detail answers `403` at once. The App should drop the cached page and go back to the list.

Management routes (create, assign, transfer, archive, role change) keep their own rules. They already need Owner or Admin.

## Fellowship settings and description (ROO-191)

**Fellowship gets `description`.** The Fellowship object (create, list, get, covenant, the `fellowship` in an admission) adds:

```json
{"description": "We meet on Sundays after service."}
```

`description` is a string or `null`. Fellowships that existed before ROO-191 read `null`.

**Create** accepts an optional `description`:

```
POST /api/v1/fellowships
{"name": "Hillside", "description": "A new plant.", "discoverability": "private", "covenant_accepted": true}
```

Create also tightens `name` to 1–30 characters after trimming (today 1–100), the same rule as an update.

**Update settings** (new):

```
PATCH /api/v1/fellowships/{fellowshipId}
{"name": "Northside Church", "description": "Young families near the river.", "discoverability": "public"}
```

- Owner or Admin only. Response `200`: the caller's Fellowship object.
- Every field is optional. A field left out does not change. `{}` changes nothing and answers `200`.
- `name`: trimmed, then 1–30 characters. `null`, blank, or longer is `422`. A name saved before ROO-191 that is longer still reads fine. It only has to be shortened when an update sends `name`.
- `description`: trimmed, at most 300 characters. `null` or blank after trimming clears it to `null`.
- `discoverability`: `public` or `private`. It marks future search eligibility only. It never changes which publications anyone reads, and there is still no search.
- Takes the Fellowship lock, like every other change.

**Invitation preview** adds `fellowshipDescription` (string or `null`):

```json
{
  "fellowshipId": "0193…",
  "fellowshipName": "Northside",
  "fellowshipDescription": "We meet on Sundays after service.",
  "admissionPolicy": "direct",
  "expiresAt": "2026-12-07T09:00:00Z",
  "viewerState": "can_join"
}
```

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_DISCOVERABILITY` | `discoverability` not `public` or `private` (same as create) |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Caller is a Group Leader or Member (including after a demotion while the form was open) |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship was dissolved |
| 422 | — | Blank or too long `name`, too long `description`, unknown field |

Schema handoff (ROO-153 / ROO-199): `fellowship.description` nullable text, no default. No backfill.

## Invitation names (ROO-192)

**Issue** requires a `name`:

```
POST /api/v1/fellowships/{fellowshipId}/invitations
{"admission_policy": "approval", "validity": "30d", "name": "Sunday newcomers"}
```

- `name`: required. Trimmed, then 1–40 characters. Missing, `null`, blank, or longer is `422`. No released App issues invitations yet, so no older client has to be kept working.

**Invitation** (issue, list, revoke) adds `name`, a string or `null`:

```json
{"id": "0193…", "fellowshipId": "0193…", "name": "Sunday newcomers", "token": "q3V…", "admissionPolicy": "approval", "validity": "30d", "status": "active", "expiresAt": "2026-12-30T09:00:00Z", "revokedAt": null, "createdAt": "2026-11-30T09:00:00Z"}
```

- **Legacy fallback.** Invitations issued before ROO-192 (development and staging data only) have `name: null`. New ones never do. The server never makes one up. The App shows a local label from the invitation itself, for example "邀請 · 2026/11/30" (created date), and never saves that label back.
- Revoking or expiring keeps the name, so the list still says which link stopped working.
- **Only managers see the name.** The invitee preview never carries it. It is an internal label, not a greeting.
- Nothing else changes: direct/approval, validity, token, QR, revocation, capacity, Covenant, and reentry rules are as in [fellowship-admission.md](fellowship-admission.md).
- No rename route yet.

Schema handoff: `fellowship_invitation.name` `String(40)`, nullable only for the rows that exist before ROO-192, no default. No backfill.

## Publication scope, Group, and own filters (ROO-193)

`GET /api/v1/fellowships/{fellowshipId}/publications` adds three optional filters. They combine with AND with each other and with `kind`, `pinned`, and `gathering_schedule`:

| Query | Values | Meaning |
| --- | --- | --- |
| `scope` | `fellowship` or `groups` | `fellowship`: Fellowship-wide audience only. `groups`: any Group audience |
| `group_id` | Group id | Audience includes this Group. Implies `scope=groups`. |
| `own` | `true` or `false` | `true`: only the caller's own publications, as defined below |

- **Before paging.** The server applies every filter to what the caller may read, then counts and pages. `total` and `totalPages` describe the filtered list, so every page is full except the last.
- **Filters only narrow.** A `group_id` the caller cannot read (another Group for a Member, or the former Group after a transfer) answers `200` with an empty page. Owners and Admins may pass any Group of the Fellowship, archived ones included, to read its history.
- **Own means this membership.** `own=true` returns what the caller wrote under their current membership and has not withdrawn. It includes:
  - hidden ones. The author reads them through the own-content path below.
  - ones in an archived Group,
  - ones addressed to a Group the caller has since left by transfer.

  Hidden and transferred-away items come through the own-content path ([fellowship-publications.md](fellowship-publications.md#comments-and-encouragements)): `commentCount` and `prayer.prayerCount` are `null`, `viewer.canComment` is `false`, and only `canWithdraw` stays `true`.
- After leaving and rejoining, earlier publications belong to the old membership: `own=true` does not return them.
- Withdrawn publications are never returned. `own=false` is the same as leaving `own` out.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_PUBLICATION_FILTER` (new) | Unknown `scope` (`public` is a visibility, not a scope); `scope=fellowship` with `group_id` |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 404 | `FELLOWSHIP_GROUP_NOT_FOUND` | `group_id` is not a Group of this Fellowship |
| 422 | — | `group_id` not a UUID, `own` not a boolean |

### Occurrence paging (ROO-185)

Regular-gathering occurrences move to cursor paging under [ROO-185](https://linear.app/jayhsia/issue/ROO-185): `GET …/gathering/occurrences?after=YYYY-MM-DD&limit=10` → `{"items": [...], "nextAfter": "YYYY-MM-DD"}`. That ticket owns the contract, its fixtures, and its errors in [fellowship-publications.md](fellowship-publications.md). This page adds nothing to it, and the publication filters above never page occurrences.

## Clear care tracking (ROO-194)

```
DELETE /api/v1/fellowships/{fellowshipId}/care/members/{userId}/tracking
```

No body. Response `200`: the care record ([fellowship-care.md](fellowship-care.md)) with `tracking: null`.

- **No tracking is not completed.** `null` means nobody is following up. `completed` means somebody did.
- **The request is untouched.** An open request and its `acknowledgedAt`/`acknowledgedByUserId` stay exactly as they were. A cancelled request stays cancelled.
- **Idempotent.** Clearing with no tracking answers `200` with the same record.
- **No notification.** Clearing never sends `care.requested` or anything else.
- **Fresh start.** The next `PUT …/tracking` identifies the need again: `identifiedAt` and `identifiedByUserId` are that new write.
- **Same authority as tracking.** Owners and Admins for the whole Fellowship, a Group Leader for the Group they lead, nobody for themselves. Checked against the current membership on every call.
- Takes the Fellowship lock.

| Status | `error_code` | When |
| --- | --- | --- |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | Wrong role, another Group, an Unassigned member for a Group Leader, self, or the member was transferred away |
| 404 | `FELLOWSHIP_MEMBER_NOT_FOUND` | `userId` is not a current member (for example, they left) |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship was dissolved |

**Status-to-UI mapping** (accepted from the prototype). The request and tracking show as two separate rows:

| Data | Manager sees | Member sees (own request only) |
| --- | --- | --- |
| `request: null` | 無主動請求 | 希望有人關心你嗎？ |
| `request.status: open`, `acknowledgedAt: null` | 主動請求關懷 | 你已提出關懷請求 · 等待帶領者回應 |
| `request.status: open`, `acknowledgedAt` set | 請求已回應 | 你已提出關懷請求 · 帶領者已回應 |
| `tracking: null` | 尚無追蹤 | (never shown) |
| `tracking.status: pending` | 待關懷 | (never shown) |
| `tracking.status: following_up` | 跟進中 | (never shown) |
| `tracking.status: completed` | 已完成 | (never shown) |

"Responded" is derived from `acknowledgedAt` only. There is no responded status.

## Homepage metadata (ROO-195)

Every Fellowship object (create, list, get, covenant, PATCH, the `fellowship` in an admission) adds:

```json
{
  "activeMemberCount": 7,
  "operatingGroupCount": 2,
  "capacity": {"maxActiveMembers": 50, "maxGroupMembers": 15},
  "myGroup": {"id": "0193…", "name": "Young adults", "memberCount": 2, "isGroupLeader": false}
}
```

- `activeMemberCount`: current members, everyone counted once, managers included.
- `operatingGroupCount`: Groups with `status: active`. `0` is a valid state.
- `capacity`: the live system settings `fellowship.max_active_members` and `fellowship.max_group_members`, read on every response. The App must not hard-code 50 or 15.
- `myGroup`: the caller's own Group, or `null` when they have none (Unassigned Member, or an Owner/Admin outside every Group). `memberCount` counts that Group. `isGroupLeader` is `true` for a Group Leader and for an Owner/Admin in a Group. Leadership is `role` plus `myGroup.isGroupLeader`.

**Counts versus the directory.** Every current member reads these counts, including a Member whose directory shows only their Group and an Unassigned Member whose directory is empty. Counts carry no names, ids, or per-Group breakdown beyond the caller's own Group. Never compute a total from a directory list. The list may be scoped (see `visibleScope`).

`isPrimary` and Primary Fellowship behavior are unchanged. A non-member still gets `403 FELLOWSHIP_NOT_MEMBER`.

## Privacy disclosure report reason (ROO-196)

`reason` adds `privacy_disclosure`: the publication discloses another person's private information. The full list, in the order the App and admin console show it:

`spam` · `harassment` · `hate` · `sexual_content` · `violence_or_harm` · `privacy_disclosure` · `other`

| Value | zh-TW | en |
| --- | --- | --- |
| `privacy_disclosure` | 洩露他人隱私 | Shares someone's private information |

- Accepted on `POST …/publications/{publicationId}/reports`, returned in the receipt, and in the platform queue and detail (`/admin/api/v1/support/fellowship-reports`).
- Everything else is as in [fellowship-reports.md](fellowship-reports.md): confidential reporter, one open report per person (a repeat returns the same report, whatever the reason), no automatic hiding or punishment, platform RBAC.
- Older reports and clients are unaffected. The admin console must render an unknown future reason as its raw value, not fail.

Schema handoff: the report reason CHECK constraint gains `privacy_disclosure`. The Alembic hook from ROO-133 detects changed value lists, but a human still authors and applies the migration (ROO-153).

## Fixtures

Representative JSON for each gap lives in [`docs/api/fixtures/fellowship-prototype-gaps/`](fixtures/fellowship-prototype-gaps/):

| File | Gap |
| --- | --- |
| `cast.json` | Shared people, Groups, and ids |
| `directory.json` | ROO-190 |
| `settings.json` | ROO-191 |
| `invitations.json` | ROO-192 |
| `publications.json` | ROO-193 |
| `care.json` | ROO-194 |
| `homepage.json` | ROO-195 |
| `reports.json` | ROO-196 |

**The cast.** Northside has 7 members: Joy (Owner, no Group), Tim (Admin, no Group), Lydia (Group Leader) and Mark in Young adults, Paul (Group Leader) and Anna in Couples, and Grace (unassigned). Students 2025 is archived. Ruth is not a member. Capacity is 50 per Fellowship and 15 per Group. Ids are fixed, so fixtures can refer to each other.

**A case:**

```json
{
  "name": "members.member_sees_own_group",
  "kind": "success",
  "contractStatus": "planned",
  "caller": "mark",
  "summary": "…",
  "request": {"method": "GET", "path": "/api/v1/fellowships/…/members", "query": {}, "body": null},
  "response": {"status": 200, "model": "portal.serializers…:MemberListResponse", "body": {…}}
}
```

- `kind`: `success`, `empty`, `denied`, `stale` (the caller's membership changed after the client cached its data), or `invalid`. Every file has the first four.
- `contractStatus`: `implemented` means the API answers this today: the same status, `error_code`, and success body shape. `planned` means it will after the ticket ships. `detail` texts are only examples. Never branch on them.
- `caller`: a key in `cast.json`. `model`: the server serializer (for the backend test only, clients ignore it).
- Error bodies use the real envelope with `error_code`.

`tests/contracts/test_fellowship_prototype_gap_fixtures.py` checks that requests are snake_case, success bodies are camelCase, error codes exist, `implemented` bodies match today's serializers exactly, and `planned` bodies only add fields. Clients copy the files into their own test fixtures. When a backend ticket ships, it flips its cases to `implemented`, and the test then holds them to the real serializer.

## New error codes

| Code | Status | Ticket |
| --- | --- | --- |
| `FELLOWSHIP_INVALID_PUBLICATION_FILTER` | 400 | ROO-193 |

All other refusals reuse existing codes.

## Not in this contract

- Fellowship search or discovery. Discoverability only marks eligibility.
- Renaming an invitation after issue.
- Care notes, care history, or notifications on clearing.
- A per-Group member count for Groups other than the caller's, for non-managers.
- Reporting comments, and un-hiding.
- Occurrence paging: [ROO-185](https://linear.app/jayhsia/issue/ROO-185).
