# Fellowship publications: HTTP contract

Contract for Posts, Shares, Announcements, Prayer requests, and Gatherings with explicit audiences, and for prayer, RSVPs, and comments on them ([ADR 0017](../adr/0017-fellowship-and-group-boundaries.md), ROO-131, ROO-133, ROO-135, ROO-137, ROO-231, ROO-236), and for public publishing with anonymous reduced reads (ROO-139). Reporting and platform moderation are in [fellowship-reports.md](fellowship-reports.md) (ROO-145). The Flutter lists, composers, and homepage summaries (ROO-132), the Prayer wall and comment journeys (ROO-134), the gathering journeys (ROO-136), the public publishing and anonymous reading journeys (ROO-140), and the API specification in `rooted-docs` depend on this page. Persistence rollout steps are in [docs/migrations/roo-131-fellowship-publications-checklist.md](../migrations/roo-131-fellowship-publications-checklist.md), [docs/migrations/roo-133-fellowship-prayer-comments-checklist.md](../migrations/roo-133-fellowship-prayer-comments-checklist.md), [docs/migrations/roo-135-fellowship-gatherings-checklist.md](../migrations/roo-135-fellowship-gatherings-checklist.md), [docs/migrations/roo-137-gathering-occurrence-changes-checklist.md](../migrations/roo-137-gathering-occurrence-changes-checklist.md), [docs/migrations/roo-139-public-publications-checklist.md](../migrations/roo-139-public-publications-checklist.md), and [docs/migrations/roo-236-gathering-map-link-destinations-checklist.md](../migrations/roo-236-gathering-map-link-destinations-checklist.md). Group membership, transfer, and archive are in [fellowship-groups.md](fellowship-groups.md); leaving and removal are in [fellowship-departure.md](fellowship-departure.md).

Every route needs a signed-in End user (`Authorization: Bearer …`), except the [public reads](#public-reads-no-sign-in), which need none. Responses are camelCase JSON with no `data` wrapper. Requests may use snake_case. The author is always the caller; no request carries an author, role, or actor.

## Rules

- **Kinds.** `post` (fellowship life and general conversation), `share` (devotional insight or faith response), `announcement` (important information), `prayer` (a Prayer request), `gathering` (a Regular gathering or a One-time gathering/activity; see [Gatherings](#gatherings)). They share one publication identity, audience model, and comment contract.
- **Audience.** Every publication has an explicit audience, fixed when it is published:
  - `fellowship`: the whole Fellowship, with no Groups.
  - `groups`: one or more distinct Groups of **the same Fellowship**. A Group from another Fellowship is `404 FELLOWSHIP_GROUP_NOT_FOUND`, the same as a Group that does not exist. An archived Group is `409 FELLOWSHIP_GROUP_ARCHIVED`.
- **Owners and Admins read every internal publication**, whatever its audience. Responses say so with `visibleToManagers: true`; a composer should show this notice. A Group audience is not secrecy from Owners and Admins.
- **Who may publish what.**

  | Kind | Owner / Admin | Group Leader | Member |
  | --- | --- | --- | --- |
  | Post, Share, Prayer request | Fellowship, any one Group, or several Groups | Fellowship or own Group | Fellowship or own Group |
  | Announcement, Gathering | Fellowship, any one Group, or several Groups | Own Group only | No |

  An Unassigned Member publishes Fellowship-wide only. An Owner or Admin who leads a Group keeps their Owner/Admin reach. `GET …/audience-options` returns exactly these choices for the caller.

- **Who reads what.**
  - Owners and Admins: every publication that is not withdrawn, including hidden ones and archived-Group history.
  - The author: their own publications while they remain in the Fellowship, including after a Group transfer, after the Group is archived, and while hidden. This own-content path does not open any other publication of the former Group.
  - Everyone else in the Fellowship: active Fellowship-wide publications, and active publications addressed to the operating Group they belong to now.
  - Leaving or removal ends every path, including the author's own: `403 FELLOWSHIP_NOT_MEMBER`. Rejoining does not bring it back. Authorship belongs to the membership it was written under, so after a rejoin the old publications are read like anyone else's (Fellowship-wide ones only) and can no longer be edited or withdrawn.
  - A publication the caller may not read is `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`, the same as one that does not exist.
- **Editing** changes `title`, `body`, and `lessonDate` only (plus a Gathering's arrangement; see [Gatherings](#gatherings)). Only the author edits, and only while the publication is active and they could still publish it to the same audience: not after a transfer out of the Group, a demotion that removes Announcement rights, or an archive. The audience never changes. To reach a wider audience, publish a new publication; existing comments stay with the old one.
- **Withdrawal** is the author's own removal, allowed while they remain a member, even after transfer, archive, or hiding. Nobody reads a withdrawn publication. Withdrawing again succeeds and changes nothing.
- **Hiding** is moderation without rewriting. Owners and Admins hide any publication in their Fellowship. A Group Leader hides only publications addressed solely to the operating Group they lead; Fellowship-wide and multi-Group publications need an Owner or Admin; a Group Leader reports them instead ([fellowship-reports.md](fellowship-reports.md)). A platform Admin User may also hide a reported publication from the moderation queue; the result is the same `hidden` status. Hiding again succeeds and changes nothing. A hidden publication cannot be edited or pinned. There is no un-hide route yet. A Group Leader who hides a publication stops seeing it (only Owners, Admins, and the author read hidden content).
- **Pinning** applies to active Announcements only, by anyone who may publish an Announcement to that audience. Lists show pinned items first (most recently pinned first), then newest first. Withdrawing or hiding unpins.
- **Shares and Daily lessons.** A Share may carry `lesson_date`, the calendar date of the Daily lesson it responds to ([ADR 0010](../adr/0010-calendar-daily-lesson-remove-series-and-plans.md)). Other kinds refuse it. The server stores the date only; it never copies Lesson note text, journals, or personal prayers. A Share is always written explicitly by its author.
- **Archive.** An archived Group accepts no new publications, edits, pins, comments, prayer, or outcome changes. A publication with **any** archived audience Group counts as archived for these, even if its other Groups still operate. Its history (text, comments, prayer count) stays with it and is never copied to replacement Groups.
- **Visibility.** Every publication is `internal` (the default) or `public`, chosen when it is published. Public is **not** an audience: a public publication is Fellowship-wide inside the Fellowship, read by members exactly like any other Fellowship-wide one, and **also** served as a reduced copy to anyone through the [public reads](#public-reads-no-sign-in). `scope: "public"` stays `400 FELLOWSHIP_INVALID_AUDIENCE`.
  - **Only Owners and Admins** publish publicly (`403 FELLOWSHIP_PERMISSION_DENIED` for anyone else).
  - **Only Posts, Announcements, and Gatherings, and only Fellowship-wide.** **Prayer requests and Shares are never public**, and neither is a single- or multi-Group audience, whoever publishes: `400 FELLOWSHIP_PUBLIC_PUBLICATION_NOT_ALLOWED`. The database refuses such a row too.
  - **Fixed once published.** Editing never changes visibility (`visibility` in an edit body is `422`), so no existing publication, internal or Group-restricted, converts to public. To reach the public, publish a new publication; the old one keeps its comments.
  - **Fellowship discoverability never overrides it.** A private Fellowship's public publication is publicly readable; a public Fellowship's internal publications never are.
  - Hiding or withdrawing a public publication removes its public copy at once. Leaving the Fellowship does not; public reading is independent of membership.
  - `GET …/audience-options` returns `canPublishPublicly` for the caller and kind.
- **Concurrency.** Publish, edit, withdraw, hide, pin, pray, outcome changes, RSVPs, and comment add/withdraw lock the Fellowship row first, the same lock Group transfer and archive take. Nothing can land in a Group that is being archived, and an author being transferred cannot edit in between.

### Prayer requests

- **Outcome** is separate from `status`. A new Prayer request is `ongoing`. Its author may mark it `answered`, with an optional `answerNote`, and may set it back to `ongoing` (which clears the note and `answeredAt`). Marking it answered again keeps the first `answeredAt` and replaces the note. An answered request stays readable to the same audience.
- **Withdrawal is not an answer.** Withdrawing uses the normal withdraw route and removes the request for everyone. It never sets `answered`.
- **Who sets the outcome:** the author only, under the same rule as editing: the request is active, and the author could still publish it to the same audience. Not after a transfer out of the Group, not while hidden, not in an archive.
- **Prayer (代禱).** `PUT …/prayed` records that the caller prayed. It counts **each End user once per request**, enforced by a unique key in the database: repeated taps, retries, and concurrent duplicates all leave one row. Repeating it returns `200` with the same count. There is no "un-pray". Leaving the Fellowship does not remove a past prayer from the count; a rejoined person who already prayed still counts once.
- **Who may pray:** anyone who may comment (below), only on an `ongoing` request. An answered request refuses new prayer (`409 FELLOWSHIP_PRAYER_ANSWERED`); someone who already prayed still gets `200`.
- **Identities.** Responses carry only `prayerCount` and the caller's own `hasPrayed`. No route lists who prayed.

### Gatherings

- **Two schedules.** A `regular` gathering repeats weekly: `weekday` (`monday` … `sunday`), local `startTime`, and an IANA `timeZone`. A `one_time` gathering or activity has a local `startDate`, `startTime`, and `timeZone`. The schedule is fixed: a Regular gathering never becomes One-time or the reverse (`400 FELLOWSHIP_GATHERING_SCHEDULE_FIXED`); publish a new Gathering instead.
- **Time zones.** Every time is wall-clock time in the gathering's own IANA zone, never the viewer's device zone and never a stored UTC hour, so daylight saving keeps the local time. `startTime` is whole minutes (`HH:MM`). Only IANA names (`Asia/Taipei`, `America/New_York`) are accepted; offsets like `+08:00` are not. A One-time gathering also returns `startsAt`, its start instant in UTC, computed from the zone. A local time that daylight saving skips (such as 02:30 on the spring-forward day in New York) is refused; a repeated one (the fall-back hour) means its first occurrence.
- **Formats and location.**

  | `format` | `destination` | `online` |
  | --- | --- | --- |
  | `in_person` | required | refused |
  | `online` | refused | required |
  | `hybrid` | required | required |

  `online` is `{url}`, an `http` or `https` join link, kept apart from the destination. A hybrid gathering may carry a map link and a join link at the same time; they never stand in for each other.
- **Destination modes (ROO-236).** A `destination` is in exactly one `mode`:

  | `mode` | Required | Optional | Must be absent | Members |
  | --- | --- | --- | --- | --- |
  | `address` | `address` | `name` (venue), `coordinates` (deprecated) | `map_url` | Copy the address, or hand it to a navigation App |
  | `link` | `name` (display name), `map_url` | — | `address`, `coordinates` | See the name with an external-link icon; open `mapUrl` as given |

  - A request without `mode` is an `address` destination, so clients from before ROO-236 keep working unchanged. `mode` is never inferred from which fields are present: `{"name": "Hall", "map_url": "…"}` without `mode: "link"` is refused.
  - Text is trimmed; a blank optional field becomes `null`. A blank field of the **other** mode is dropped (treated as absent). A non-blank field of the other mode is refused (`400 FELLOWSHIP_INVALID_GATHERING`); the server never keeps it alongside the chosen mode, so switching modes in an edit, an occurrence change, or a rule change leaves nothing of the old mode behind.
  - Limits: `name` up to 120 characters, `address` up to 300, `map_url` up to 2048 (`422` when longer).
  - Responses always carry all five keys: `mode`, `name`, `address`, `mapUrl`, `coordinates`. Fields of the other mode are `null`. A `link` destination's `address` is `null`; the server never invents one.
- **Supported map links.** `map_url` must be an official Google Maps or Apple Maps `https` share link. The host must match **exactly** (no other subdomain, suffix, port, or trailing dot), with this path family:

  | Host | Path |
  | --- | --- |
  | `maps.app.goo.gl` | any non-empty path (the Google Maps share button) |
  | `goo.gl` | `/maps/…` (older Google Maps short links) |
  | `www.google.com`, `google.com` | `/maps` or `/maps/…` |
  | `maps.google.com` | `/maps` or `/maps/…`, or `/` with a query (such as `/?q=…`); never `/url` or other paths |
  | `maps.apple.com` | any non-root path (such as `/place?…`), or `/` with a query (such as `/?address=…`); never the bare host |
  | `maps.apple` | `/p/…` (Apple Maps short links from iOS 26) |

  Refused: `http` and other schemes, other hosts (including country domains such as `google.com.tw`, and look-alikes such as `maps.apple.com.example.org`), user names or passwords, explicit ports, backslashes, whitespace, and control characters. The link is stored and returned exactly as sent (after trimming). The server never fetches, expands, follows redirects of, scrapes, geocodes, or reads coordinates from it, so it never checks that the link still resolves.
- **Coordinates are deprecated.** In `address` mode the server still accepts and returns `coordinates` that a client sends, and keeps those already stored, but nothing uses them and the server never resolves an address into them. `link` mode refuses them. New clients should omit them.
- **Map-link rollout.** A `link` destination has `address: null`, which Apps from before ROO-235 cannot read. Until the server enables map links (`GATHERING_MAP_LINKS_ENABLED`; see the [migration checklist](../migrations/roo-236-gathering-map-link-destinations-checklist.md#rollout)), every write with `mode: "link"` (publish, edit, occurrence change, rule change, and their previews) is `400 FELLOWSHIP_GATHERING_MAP_LINKS_DISABLED`, and `address` destinations keep working. Reads always return whatever is stored. This also covers re-sending a stored link: while map links are off, a Gathering that already has a link destination can only be edited (even just its title) by switching it to an `address`.
- **Title.** A Gathering needs a `title` (its name). `body` is its description.
- **Who organizes.** Same as Announcements: Owners and Admins for any audience, Group Leaders for their own operating Group, Members never. `GET …/audience-options?kind=gathering` returns these choices.
- **Editing** follows the publication rule (author only, active, could still publish to the same audience). The edit body must include the whole `gathering` arrangement.
  - For a **One-time** gathering the arrangement replaces the old one in place. Existing RSVPs stay even when the date or place changes. The audience gets a `gathering.schedule_changed` push when the time, place, or link changes. The push does not clear RSVPs, so a client changing the date should still tell the organizer that earlier answers were for the old arrangement.
  - For a **Regular** gathering the weekly rule is owned by the dated change routes below, never rewritten in place. An edit whose `gathering` arrangement differs from the stored weekly rule (schedule aside) is `400 FELLOWSHIP_USE_GATHERING_CHANGE`; use occurrence-changes or rule-changes instead. An edit that keeps the same arrangement but changes `title`, `body`, or `lessonDate` still works, and so does changing the schedule kind (still refused with `FELLOWSHIP_GATHERING_SCHEDULE_FIXED`).
- **Regular gatherings have no RSVP.** `rsvp` is `null`, `viewer.canRsvp` is `false`, and `PUT …/rsvp` answers `400 FELLOWSHIP_NOT_A_ONE_TIME_GATHERING`. Clients must not show attendance buttons or counts for them. This holds for every occurrence, including ones with an exception.

#### Occurrences, exceptions, and dated rules (Regular gatherings, ROO-137)

- **An occurrence** is one weekly meeting of a Regular gathering. Its stable identity is `originalDate`: the local calendar date under the rule that produced it, in the gathering's time zone. `startDate` is where it actually falls (it differs from `originalDate` only after a reschedule). `startsAt` is the UTC instant, computed from the zone so daylight saving keeps the local time; it is `null` for a cancelled occurrence. `isCancelled` and `hasException` say whether an explicit exception shaped it.
- **Listing occurrences.** `GET …/gathering/occurrences?after=&limit=` pages the Regular gathering **forward** from today in the gathering's time zone (dated rules and exceptions applied). There is no total: a weekly series never ends. It is readable by anyone who may read the gathering. Cancelled occurrences stay in the list, marked `isCancelled`. Past originals that were rescheduled onto today or later still appear on the first page. Occurrences never carry RSVP data.
- **A single-occurrence change** (organizer only, same rule as editing) targets one `originalDate`:
  - `reschedule`: move it to a new local `startDate` (and optionally a new `startTime`, `format`, `destination`, `online`).
  - `update`: change the `startTime`, `format`, `destination`, or `online` without moving the date.
  - `cancel`: drop that one meeting; later occurrences are untouched.
  - `restore`: remove the exception, bringing the original occurrence back. Restoring an occurrence that has no exception is `400 FELLOWSHIP_INVALID_OCCURRENCE_CHANGE`.
  - The `originalDate` must be an original occurrence under the current rules, or already carry an exception; otherwise `404 FELLOWSHIP_OCCURRENCE_NOT_FOUND`. An override follows the same format/location rules as any arrangement (`400 FELLOWSHIP_INVALID_GATHERING` otherwise).
- **A dated rule change** (organizer only) sets a new weekly arrangement from an inclusive local `effectiveFrom` onward: earlier dates keep the earlier rule, later dates use the new one. Exceptions are never dropped: an exception whose `originalDate` is on or after `effectiveFrom` is reported in `preservedExceptions` and survives the change. A rule change never rewrites the past: `effectiveFrom` before today in the gathering's time zone is `400 FELLOWSHIP_INVALID_OCCURRENCE_CHANGE`. A rule change whose `effectiveFrom` is on or before an existing later rule's date is `409 FELLOWSHIP_CONFLICTING_GATHERING_RULE`.
- **Rules on every read (ROO-231).** Every read of a Regular gathering (get, both list orders, the publish/edit/RSVP responses, and the public copy) carries `gathering.rules`, so a client never rebuilds rules from occurrences (an occurrence carries no effective date, and an exception hides the rule it overrides):
  - `rules[0]` is the rule in force **today** in the gathering's time zone (the series-starting `timeZone`, the same "today" `…/gathering/occurrences` pages from). Its `effectiveFrom` is the local date it took effect, or `null` when it is the series-starting arrangement.
  - Later items are the scheduled future rules, ordered by `effectiveFrom`. Rules that stopped applying before today are left out.
  - Each item carries its own `timeZone`, `weekday`, `startTime`, `format`, `destination`, and `online`, with the same meaning as the arrangement.
  - The top-level arrangement fields keep their meaning: they are the **series-starting** arrangement, not the rule in force. An edit that sends them back unchanged still passes the `FELLOWSHIP_USE_GATHERING_CHANGE` check. Show the rule in force (and the next scheduled change) from `rules`; prefill a further rule change from the **last** `rules` item.
  - **Earliest allowed `effective_from`** for a new rule change: the later of today (in the gathering's time zone) and the day after the last `rules` item's `effectiveFrom`. A date before today is `400 FELLOWSHIP_INVALID_OCCURRENCE_CHANGE`; a date on or before the last item's `effectiveFrom` is `409 FELLOWSHIP_CONFLICTING_GATHERING_RULE`. When the last item's `effectiveFrom` is `null` (no dated rule exists yet), today is the earliest.
  - `rules` is `null` for One-time gatherings; `gathering` itself is `null` for every other kind.
- **Preview then apply.** Each change has a `…/preview` route and an apply route that return the **same** `GatheringChangePreview` shape (`before`, `after`, `preservedExceptions`), so a client can confirm what it previewed is what persisted. Preview saves nothing; apply persists the exception or rule version. The preview window is `previewWeeks` weeks from the change (default 8, maximum 26) for a rule change, and the affected weeks for an occurrence change.
- **Only Regular gatherings** have occurrences and dated rules. These routes on a One-time gathering (or any other kind) answer `400 FELLOWSHIP_NOT_A_REGULAR_GATHERING`.
- **RSVP (One-time only).** `PUT …/rsvp` with `attending`, `uncertain`, or `unavailable`. Each End user has **one current answer**: a new answer replaces the previous one (unique per person and gathering in the database), and repeating the same answer changes nothing. There is no "clear my answer" yet.
  - Who may answer: anyone who may comment (below). Hidden: `409 FELLOWSHIP_PUBLICATION_HIDDEN`. Any archived audience Group: `409 FELLOWSHIP_GROUP_ARCHIVED`. The own-content path: `403 FELLOWSHIP_PERMISSION_DENIED`.
  - An answer belongs to the membership it was given under, like authorship. `rsvp.counts` counts answers whose membership is still active: someone who leaves stops counting, and rejoining does **not** bring their old answer back (`viewerAnswer` is `null` until they answer again). Someone transferred to another Group keeps their answer in the count, though they can no longer read the gathering. `counts` is `null` on the own-content path. `rsvp.viewerAnswer` is the caller's own answer. **No route lists who answered.**
- **Lists.** `GET …/publications?kind=gathering` lists Gatherings; `gathering_schedule=regular` or `one_time` narrows to one schedule (and implies Gatherings). Default order (`order=published`) is the shared one (pinned first, then newest). Pass `order=next_start` to list upcoming Gatherings soonest-first by their next start instant in UTC (ties broken by `createdAt` ascending, then `id` ascending):
  - A **One-time** gathering counts when its `startsAt` is now or later; past ones are excluded.
  - A **Regular** gathering counts by its earliest non-cancelled effective occurrence (dated rules and exceptions applied, the same rules as `…/gathering/occurrences`) whose start instant falls within the **52-week** look-ahead from now; a Regular gathering whose occurrences are all cancelled within that 52-week look-ahead is excluded.
  - Each item in `order=next_start` populates `gathering.nextStart` (`startDate`, `startTime`, `timeZone`, `startsAt`) with that effective next start, so clients can render "next on Fri 12 Dec" without a second request per Gathering. On publish-order lists, single-publication reads, and public reads, `gathering.nextStart` is `null`.
- **Public representation.** A public Gathering's public copy carries `gathering` (schedule, time zone, format, destination, and `rules`) as members see it, plus its occurrences for a Regular gathering. A `link` destination's `mapUrl` is part of the place and stays in the public copy. It **never** carries the online join link: `online` is always `null` there, at the top level and in every `rules` item, while `format` still says `online` or `hybrid`. A join link (often with a passcode) is for members only. `rsvp`, comments, and every count are omitted too (see [Public reads](#public-reads-no-sign-in)).

### Comments and Encouragements

- One comment contract for every kind. A comment on a Prayer request is what the App calls an **Encouragement**. Comments are flat (no replies) and up to 1000 characters.
- **Reading a thread** follows the publication's audience, not the author's own-content path:
  - Owners and Admins: every thread of a publication that is not withdrawn, including hidden ones and archived-Group history.
  - Everyone else: threads of **active** publications in their current audience (Fellowship-wide, or a Group they are in now that still operates).
  - The author's own-content path (after a transfer out of the Group, or while their publication is hidden) shows the publication but **not** its responses: `commentCount` and `prayer.prayerCount` are `null`, and the comment and prayer routes answer `403 FELLOWSHIP_PERMISSION_DENIED`. The outcome stays visible.
- **Commenting** needs thread access plus an active publication whose audience Groups all still operate.
- **Withdrawing a comment** is the comment author's own removal, under the membership they wrote it with. It works even where they can no longer read the thread (transfer, archive, hiding), so nobody is stuck with their words. Nobody reads a withdrawn comment. Repeating it succeeds. Managers cannot withdraw other people's comments (moderation: ROO-145).
- **Audiences never widen.** Comments belong to one publication. Publishing a wider audience means a new publication with an empty thread.
- **Leaving** ends every path, own comments included (`403 FELLOWSHIP_NOT_MEMBER`). After rejoining, old comments are no longer the person's own.

## Shapes

**Publication**:

```json
{
  "id": "0193…",
  "fellowshipId": "0193…",
  "kind": "share",
  "title": "Psalm 23",
  "body": "The Lord is my shepherd…",
  "lessonDate": "2026-11-28",
  "audience": {
    "scope": "groups",
    "groups": [{"id": "0193…", "name": "Young adults", "status": "active"}],
    "visibleToManagers": true
  },
  "visibility": "internal",
  "author": {"userId": "0193…", "displayName": "Lydia"},
  "status": "active",
  "isPinned": false,
  "pinnedAt": null,
  "createdAt": "2026-11-28T12:00:00Z",
  "editedAt": null,
  "prayer": null,
  "commentCount": 0,
  "viewer": {"canEdit": true, "canWithdraw": true, "canHide": false, "canReport": false, "canPin": false, "canComment": true, "canPray": false, "hasPrayed": false, "canUpdatePrayerOutcome": false, "canRsvp": false}
}
```

- `audience.groups` is empty for `scope: "fellowship"`. Group `status` is `active` or `archived`.
- `visibility` is `internal` or `public`. Only a Fellowship-wide Post, Announcement, or Gathering is ever `public`.
- `status` is `active` or `hidden`. Only Owners, Admins, and the author ever receive `hidden`.
- `author` is `null` once the author's account is deleted: only Announcements and Gatherings are retained, and the App shows "此帳號已刪除" ([account-deletion.md](account-deletion.md)). `displayName` may be `null`.
- `prayer` is `null` for every kind but `prayer`. `gathering` is `null` for every kind but `gathering`. `rsvp` is `null` for every kind but a One-time gathering.
- `commentCount` counts comments not withdrawn. It and `prayer.prayerCount` are `null` when the caller reads the publication only through the own-content path (see Comments).
- `viewer` comes from the same rules the server enforces. Use it to show or hide actions; the server still checks every request. `canPray` is `false` once `hasPrayed` is `true`. `canRsvp` is `true` only for a One-time gathering the caller may answer (it stays `true` after answering, since a new answer replaces the old one). `canReport` is `true` for every reader except the author ([fellowship-reports.md](fellowship-reports.md)); it stays `true` after reporting, since a repeat returns the same report.

A Prayer request:

```json
{
  "kind": "prayer",
  "title": "Surgery",
  "body": "Please pray for my mother.",
  "prayer": {"outcome": "answered", "answeredAt": "2026-11-30T09:00:00Z", "answerNote": "She is home.", "prayerCount": 4},
  "commentCount": 2,
  "viewer": {"canEdit": true, "canWithdraw": true, "canHide": false, "canReport": false, "canPin": false, "canComment": true, "canPray": false, "hasPrayed": false, "canUpdatePrayerOutcome": true, "canRsvp": false}
}
```

(Other fields as above.)

A One-time gathering (hybrid, with a map link and a join link):

```json
{
  "kind": "gathering",
  "title": "Christmas Eve service",
  "body": "Carols and dinner.",
  "gathering": {
    "schedule": "one_time",
    "timeZone": "Asia/Taipei",
    "weekday": null,
    "startDate": "2026-12-24",
    "startTime": "19:00",
    "startsAt": "2026-12-24T11:00:00Z",
    "nextStart": null,
    "format": "hybrid",
    "destination": {"mode": "link", "name": "Grace Church, room 3F", "address": null, "mapUrl": "https://maps.app.goo.gl/AbCdEf123", "coordinates": null},
    "online": {"url": "https://meet.example.com/abc"},
    "rules": null
  },
  "rsvp": {"counts": {"attending": 5, "uncertain": 1, "unavailable": 2}, "viewerAnswer": "attending"},
  "commentCount": 0,
  "viewer": {"canEdit": false, "canWithdraw": false, "canHide": false, "canReport": true, "canPin": false, "canComment": true, "canPray": false, "hasPrayed": false, "canUpdatePrayerOutcome": false, "canRsvp": true}
}
```

A Regular gathering (in person at an address; a hybrid rule from 2027-01-02):

```json
{
  "kind": "gathering",
  "title": "Friday fellowship",
  "gathering": {
    "schedule": "regular",
    "timeZone": "Asia/Taipei",
    "weekday": "friday",
    "startDate": null,
    "startTime": "19:30",
    "startsAt": null,
    "nextStart": {"startDate": "2026-12-12", "startTime": "20:00", "timeZone": "Asia/Taipei", "startsAt": "2026-12-12T12:00:00Z"},
    "format": "in_person",
    "destination": {"mode": "address", "name": null, "address": "Back room, 3F, 1 Main St", "mapUrl": null, "coordinates": null},
    "online": null,
    "rules": [
      {"effectiveFrom": null, "timeZone": "Asia/Taipei", "weekday": "friday", "startTime": "19:30", "format": "in_person", "destination": {"mode": "address", "name": null, "address": "Back room, 3F, 1 Main St", "mapUrl": null, "coordinates": null}, "online": null},
      {"effectiveFrom": "2027-01-02", "timeZone": "Asia/Taipei", "weekday": "saturday", "startTime": "10:00", "format": "hybrid", "destination": {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei", "mapUrl": null, "coordinates": null}, "online": {"url": "https://meet.example.com/abc"}}
    ]
  },
  "rsvp": null,
  "viewer": {"canRsvp": false}
}
```

(Other fields as above. `nextStart` is shown here as returned by `order=next_start` — e.g. a Friday gathering rescheduled onto Saturday `2026-12-12` at `20:00` — and is `null` on publish-order lists, single-publication reads, and public reads. `rules` is shown on 2026-12-08 after a rule change from `2027-01-02`: the series-starting Friday rule is still in force, and the next rule change may take effect from `2027-01-03` at the earliest.)

**Effective occurrence** (one weekly meeting after dated rules and exceptions):

```json
{
  "originalDate": "2026-03-13",
  "startDate": "2026-03-14",
  "startTime": "19:30",
  "startsAt": "2026-03-14T11:30:00Z",
  "timeZone": "Asia/Taipei",
  "format": "in_person",
  "destination": {"mode": "link", "name": "Grace Church, room 3F", "address": null, "mapUrl": "https://maps.apple.com/place?place-id=I7C250D2CDCB364A", "coordinates": null},
  "online": null,
  "isCancelled": false,
  "hasException": true
}
```

- `startsAt` is `null` when `isCancelled` is `true`. `destination` and `online` follow the same format rules as an arrangement.

**Occurrence list**: `{"items": [/* Effective occurrence */]}`, by `originalDate`.

**Gathering change preview** (returned by both the preview and the apply routes):

```json
{
  "before": [/* Effective occurrence */],
  "after": [/* Effective occurrence */],
  "preservedExceptions": [/* Effective occurrence */]
}
```

- `before` and `after` are the occurrences across the change's preview window without and with the change. `preservedExceptions` lists exceptions a rule change keeps (empty for an occurrence change). Apply returns the same shape as its preview.

**Comment**:

```json
{
  "id": "0193…",
  "publicationId": "0193…",
  "body": "Praying with you.",
  "author": {"userId": "0193…", "displayName": "Lia"},
  "createdAt": "2026-11-28T12:05:00Z",
  "viewer": {"canWithdraw": true}
}
```

**Comment page**: `{"items": [/* Comment */], "page": 0, "pageSize": 50, "total": 2, "totalPages": 1}`, oldest first.

**Publication page** (the shared pagination shape; `page` starts at 0):

```json
{"items": [/* Publication */], "page": 0, "pageSize": 20, "total": 3, "totalPages": 1}
```

**Audience options**:

```json
{
  "kind": "announcement",
  "canPublish": true,
  "fellowshipWide": false,
  "groups": [{"id": "0193…", "name": "Young adults"}],
  "multipleGroups": false,
  "canPublishPublicly": false,
  "visibleToManagers": true
}
```

`groups` lists the operating Groups the caller may target. `multipleGroups` says whether several of them may be chosen together (Owners and Admins only). `canPublishPublicly` says whether a Fellowship-wide publication of this kind may be `public` (Owners and Admins, Posts, Announcements, and Gatherings only); a composer offers the public choice only then, and only with the Fellowship-wide audience.

## Routes

All under `/api/v1/fellowships/{fellowship_id}`.

### List publications

`GET /publications?kind=&pinned=&gathering_schedule=&scope=&group_id=&own=&order=&page=0&page_size=20` → Publication page.

- `kind`: `post`, `share`, `announcement`, `prayer`, or `gathering`. Omit for every kind.
- `pinned`: `true` for pinned Announcements only, `false` for unpinned only.
- `gathering_schedule`: `regular` or `one_time`: Gatherings of that schedule only.
- `scope`: `fellowship` (Fellowship-wide audience only) or `groups` (any Group audience).
- `group_id`: audience includes this Group. Implies `scope=groups`. Unknown Group: `404 FELLOWSHIP_GROUP_NOT_FOUND`.
- `own`: `true` returns only what the caller wrote under their **current** membership and has not withdrawn (includes hidden and transferred-away items via the own-content path; excludes withdrawn). After leave and rejoin, earlier publications belong to the old membership, so `own=true` is empty. `own=false` is the same as omitting `own`.
- `order`: `published` (default: pinned first, then newest) or `next_start` (upcoming Gatherings ordered soonest-first by `gathering.nextStart.startsAt` in UTC; ties broken by `createdAt` ascending, then `id` ascending). `order=next_start` implies `kind=gathering` (passing any other `kind` is `400 FELLOWSHIP_INVALID_PUBLICATION_FILTER`), populates `gathering.nextStart` on every item, and excludes past One-time gatherings and Regular gatherings with no non-cancelled occurrence within the 52-week look-ahead.
- `page_size`: 1–100.

Every filter combines with AND with the others. The server applies them to what the caller may already read, **then** counts and pages: `total` and `totalPages` describe the filtered list. Filters only narrow. A `group_id` outside the caller's reach (another Group for a Member, or a former Group after transfer) answers `200` with an empty page. Owners and Admins may pass any Group of the Fellowship, archived ones included, to read its history. `scope=fellowship` with `group_id`, an unknown `scope` (including `public`, which is a visibility), an unknown `order`, or `order=next_start` with a `kind` other than `gathering` is `400 FELLOWSHIP_INVALID_PUBLICATION_FILTER`.

### Audience options

`GET /publications/audience-options?kind=post` → Audience options.

### Publish

`POST /publications` → `201` Publication.

```json
{
  "kind": "post",
  "title": "Saturday picnic",
  "body": "Bring a friend.",
  "lesson_date": null,
  "audience": {"scope": "groups", "group_ids": ["0193…"]},
  "visibility": "internal"
}
```

`visibility` is optional: `internal` (default) or `public` (see [Rules](#rules)); it can never be changed afterwards. `title` is optional (up to 120 characters; blank becomes `null`), except that a Gathering needs one. `body` is 1–5000 characters and may not be blank. `lesson_date` is for Shares only. `gathering` is for Gatherings only, and required for them:

```json
{
  "kind": "gathering",
  "title": "Friday fellowship",
  "body": "All welcome.",
  "audience": {"scope": "groups", "group_ids": ["0193…"]},
  "gathering": {
    "schedule": "regular",
    "time_zone": "Asia/Taipei",
    "weekday": "friday",
    "start_date": null,
    "start_time": "19:30",
    "format": "hybrid",
    "destination": {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei"},
    "online": {"url": "https://meet.example.com/abc"}
  }
}
```

The `destination` for each mode (see [Destination modes](#gatherings)):

```json
{"mode": "address", "address": "1 Main St, Taipei"}
{"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei"}
{"mode": "link", "name": "Church, room 3F", "map_url": "https://maps.apple.com/place?place-id=I7C250D2CDCB364A"}
{"name": "Grace Church", "address": "1 Main St, Taipei", "coordinates": {"latitude": 25.033, "longitude": 121.5654}}
```

The last is a request from before ROO-236: no `mode` means `address`, and the deprecated coordinates are still accepted. A hybrid gathering pairs either mode with `online`, for example `"destination": {"mode": "link", "name": "Church, room 3F", "map_url": "https://maps.app.goo.gl/AbCdEf123"}, "online": {"url": "https://meet.example.com/abc"}`.

- `schedule`: `regular` (needs `weekday`, refuses `start_date`) or `one_time` (needs `start_date`, refuses `weekday`).
- `time_zone`: IANA name, up to 64 characters. `start_time`: `HH:MM`.
- `format`: `in_person`, `online`, or `hybrid`; see the table under [Gatherings](#gatherings) for which of `destination` and `online` each needs.
- `destination.mode`: `address` (default when omitted) or `link`. `destination.name`: up to 120 characters (blank becomes `null`); required in `link` mode. `destination.address`: up to 300 characters, required and not blank in `address` mode, absent in `link` mode. `destination.map_url`: up to 2048 characters, a supported map link, required in `link` mode, absent in `address` mode. `destination.coordinates` (deprecated, `address` mode only): `latitude` −90…90 and `longitude` −180…180, both or neither (`422` otherwise).
- `online.url`: up to 2048 characters, `http` or `https`.
- Unknown fields inside `gathering` are refused (`422`).

### Get a publication

`GET /publications/{publication_id}` → Publication.

### Edit

`PUT /publications/{publication_id}` → Publication.

```json
{"title": "Saturday picnic", "body": "Bring a friend and a chair.", "lesson_date": null}
```

The body replaces all three fields. Unknown fields are refused (`422`), including `audience`. A Gathering's edit also carries the whole `gathering` object (same shape as publishing), which replaces its arrangement; its `schedule` must stay the same. Other kinds refuse `gathering`.

### Withdraw

`POST /publications/{publication_id}/withdraw` → `204`.

### Hide

`POST /publications/{publication_id}/hide` → `204`.

### Pin and unpin

`PUT /publications/{publication_id}/pin` → Publication. `DELETE /publications/{publication_id}/pin` → Publication. Both are idempotent.

### Prayer outcome

`PUT /publications/{publication_id}/prayer-outcome` → Publication.

```json
{"outcome": "answered", "answer_note": "She is home."}
```

`outcome` is `ongoing` or `answered`. `answer_note` is optional, up to 1000 characters, `answered` only; blank becomes `null`. Unknown fields are refused (`422`).

### Pray

`PUT /publications/{publication_id}/prayed` → Publication (no body). Idempotent.

### RSVP

`PUT /publications/{publication_id}/rsvp` → Publication. One-time gatherings only.

```json
{"answer": "attending"}
```

`answer` is `attending`, `uncertain`, or `unavailable`. It replaces the caller's previous answer. Unknown fields are refused (`422`).

### List occurrences (Regular gatherings)

`GET /publications/{publication_id}/gathering/occurrences?after=2026-12-04&limit=10` → Occurrence page.

```json
{
  "items": [/* Effective occurrence */],
  "nextAfter": "2027-02-12"
}
```

- Without `after`, the first page starts today in the gathering's time zone. `after` is the previous page's `nextAfter` (exclusive). `nextAfter` is the last item's `originalDate`, or `null` when the page is shorter than `limit`.
- `limit` defaults to 10, minimum 1, maximum 50 (`400 FELLOWSHIP_INVALID_OCCURRENCE_PAGE` when out of range or when `after` is not a calendar date).
- Items are ordered by `originalDate`. Only future occurrences (plus past originals moved onto today or later on the first page).
- Readable by anyone who may read the gathering. A One-time gathering, or any other kind, is `400 FELLOWSHIP_NOT_A_REGULAR_GATHERING`.

### Preview and apply an occurrence change (Regular gatherings)

`POST /publications/{publication_id}/gathering/occurrence-changes/preview` → Gathering change preview. `POST /publications/{publication_id}/gathering/occurrence-changes` → Gathering change preview (applied).

```json
{
  "original_date": "2026-03-13",
  "action": "reschedule",
  "start_date": "2026-03-14",
  "start_time": "20:00",
  "format": "hybrid",
  "destination": {"mode": "link", "name": "Church, room 3F", "map_url": "https://maps.app.goo.gl/AbCdEf123"},
  "online": {"url": "https://meet.example.com/abc"}
}
```

- `action`: `reschedule` (needs `start_date`), `update` (no new date), `cancel` (no other fields needed), or `restore` (no other fields). Unknown fields are refused (`422`).
- `format`, `destination`, and `online` follow the arrangement table and the [destination modes](#gatherings). A new `destination` replaces the occurrence's whole destination, so changing its mode keeps nothing of the old one. The apply route returns the same shape as its preview.

### Preview and apply a dated rule change (Regular gatherings)

`POST /publications/{publication_id}/gathering/rule-changes/preview` → Gathering change preview. `POST /publications/{publication_id}/gathering/rule-changes` → Gathering change preview (applied).

```json
{
  "effective_from": "2026-04-01",
  "time_zone": "Asia/Taipei",
  "weekday": "saturday",
  "start_time": "10:00",
  "format": "in_person",
  "destination": {"mode": "address", "name": "Grace Church", "address": "1 Main St, Taipei"},
  "preview_weeks": 8
}
```

- `effective_from` is the inclusive local date the new weekly rule takes effect. It must be today or later in the gathering's time zone, and later than the last `gathering.rules` item's `effectiveFrom` (see [Gatherings](#gatherings)); the next read shows the new rule in `gathering.rules` with this `effectiveFrom`. `weekday`, `start_time`, `time_zone`, `format`, `destination`, and `online` are the new arrangement (same validation as publishing). `preview_weeks` is optional, 1–26 (default 8). Unknown fields are refused (`422`).

### List comments

`GET /publications/{publication_id}/comments?page=0&page_size=50` → Comment page. `page_size`: 1–100.

### Add a comment

`POST /publications/{publication_id}/comments` → `201` Comment.

```json
{"body": "Praying with you."}
```

`body` is 1–1000 characters and may not be blank.

### Withdraw a comment

`POST /publications/{publication_id}/comments/{comment_id}/withdraw` → `204`. Idempotent for the author.

## Public reads (no sign-in)

All under `/api/v1/public/fellowships/{fellowship_id}`. No `Authorization` header is needed, and none is used: the response is the same for everyone, signed in or not, member or not. These routes are **GET only** and rate-limited per client. Like every `/api` route (Bible reading included), they sit behind the App support gate, so the App still sends its usual platform and build headers ([app-support-policy.md](app-support-policy.md)).

- **What is public.** Only active publications published `public`: hidden, withdrawn, internal, Group-restricted, Prayer requests, and Shares are `404 FELLOWSHIP_PUBLICATION_NOT_FOUND`, the same as an id that never existed or belongs to another Fellowship. A dissolved or unknown Fellowship is `404 FELLOWSHIP_NOT_FOUND`. Discoverability plays no part.
- **What is omitted.** Comments and their count, prayer data, RSVP counts and answers, a Gathering's online join link, the audience, `status`, `visibility`, `viewer` actions, and every End user id. Membership, attendance, care, and invitation data never appear. The author shows as a display name only.
- **No interaction.** Reading publicly grants nothing else. Commenting, prayer, RSVPs, and every change use the member routes above, which need a signed-in, current member: anonymous calls get `401`; signed-in non-members, including former members, get `403 FELLOWSHIP_NOT_MEMBER`.

**Public publication**:

```json
{
  "id": "0193…",
  "fellowship": {"id": "0193…", "name": "Northside"},
  "kind": "gathering",
  "title": "Christmas Eve service",
  "body": "Carols and dinner.",
  "author": {"displayName": "Olive"},
  "isPinned": false,
  "createdAt": "2026-11-28T12:00:00Z",
  "editedAt": null,
  "gathering": {/* the member Publication's gathering, with "online": null at the top level and in every "rules" item */}
}
```

- `kind` is `post`, `announcement`, or `gathering`. `gathering` is `null` for every kind but `gathering`. Its `online` (and each `rules[].online`) is always `null`, even for `online` and `hybrid` gatherings; show "online — ask the organizer" or similar instead of a link. A `link` destination keeps its `mapUrl` here: it points at the place, not at the meeting.
- `author` is `null` once the author's account is deleted ([account-deletion.md](account-deletion.md)); `displayName` may be `null`.

**Public publication page**: `{"items": [/* Public publication */], "page": 0, "pageSize": 20, "total": 1, "totalPages": 1}`, pinned first, then newest.

### List public publications

`GET /publications?kind=&gathering_schedule=&page=0&page_size=20` → Public publication page.

- `kind`: `post`, `announcement`, or `gathering`. Anything else, including `prayer` and `share`, is `400 FELLOWSHIP_INVALID_PUBLICATION_KIND`.
- `gathering_schedule`: `regular` or `one_time`. `page_size`: 1–100.

### Get a public publication

`GET /publications/{publication_id}` → Public publication.

### List a public Regular gathering's occurrences

`GET /publications/{publication_id}/gathering/occurrences?after=2026-12-04&limit=10` → Occurrence page (the same `after`/`limit`/`items`/`nextAfter` shape members get, with `online` always `null`; never RSVP).

A One-time gathering, or any other kind, is `400 FELLOWSHIP_NOT_A_REGULAR_GATHERING`. Out-of-range `limit` or an invalid `after` is `400 FELLOWSHIP_INVALID_OCCURRENCE_PAGE`.

## Errors

The usual error envelope: `{"detail": "…", "error_code": "…"}`. Every refusal below is a deliberate state answer, not a network failure. The App must show it instead of an empty or retry screen.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `FELLOWSHIP_INVALID_PUBLICATION_KIND` | `kind` is not `post`, `share`, `announcement`, `prayer`, or `gathering` (publish, list filter, audience options); on the public list, anything but `post`, `announcement`, or `gathering` |
| 400 | `FELLOWSHIP_INVALID_GATHERING` | A Gathering without a title or `gathering`; an invalid arrangement (unknown schedule, weekday, or format; missing or extra date fields; non-IANA time zone; seconds in `start_time`; a local time daylight saving skips; a destination or join link missing or not allowed for the format; unknown destination `mode`; a missing or blank field the mode requires; a field of the other mode; an unsupported map link; non-http(s) join link); unknown `gathering_schedule` list filter. `detail` names the part |
| 400 | `FELLOWSHIP_GATHERING_MAP_LINKS_DISABLED` | A `link` destination (publish, edit, occurrence change, rule change, or their previews) while the server has not enabled map links yet; use an `address` destination |
| 400 | `FELLOWSHIP_GATHERING_DETAILS_NOT_ALLOWED` | `gathering` on any other kind (publish or edit) |
| 400 | `FELLOWSHIP_GATHERING_SCHEDULE_FIXED` | Editing a Regular gathering into a One-time one, or the reverse |
| 400 | `FELLOWSHIP_USE_GATHERING_CHANGE` | Editing a Regular gathering's weekly rule in place; use occurrence-changes or rule-changes |
| 400 | `FELLOWSHIP_NOT_A_REGULAR_GATHERING` | Occurrence or rule routes on a One-time gathering or any other kind |
| 400 | `FELLOWSHIP_INVALID_OCCURRENCE_CHANGE` | Unknown `action`; a reschedule without `start_date`; restoring an occurrence that has no exception; `preview_weeks` out of range; a rule change `effective_from` before today in the gathering's time zone |
| 400 | `FELLOWSHIP_NOT_A_ONE_TIME_GATHERING` | RSVP to a Regular gathering or to any other kind |
| 400 | `FELLOWSHIP_INVALID_RSVP_ANSWER` | `answer` is not `attending`, `uncertain`, or `unavailable` |
| 400 | `FELLOWSHIP_INVALID_AUDIENCE` | Unknown scope (including `public`, which is a visibility); `fellowship` with Groups; `groups` with none or with duplicates |
| 400 | `FELLOWSHIP_INVALID_PUBLICATION_FILTER` | List `scope` is not `fellowship` or `groups` (including `public`); `scope=fellowship` with `group_id`; `order` is not `published` or `next_start`; `order=next_start` with a `kind` other than `gathering` |
| 400 | `FELLOWSHIP_INVALID_VISIBILITY` | `visibility` is not `internal` or `public` |
| 400 | `FELLOWSHIP_PUBLIC_PUBLICATION_NOT_ALLOWED` | `visibility: "public"` on a Prayer request or Share, or with a Group audience |
| 400 | `FELLOWSHIP_INVALID_OCCURRENCE_PAGE` | Occurrence list with `limit` outside 1–50, or `after` that is not a calendar date `YYYY-MM-DD` |
| 400 | `FELLOWSHIP_LESSON_DATE_NOT_ALLOWED` | `lesson_date` on a Post or Announcement |
| 400 | `FELLOWSHIP_PUBLICATION_NOT_PINNABLE` | Pinning anything but an Announcement |
| 400 | `FELLOWSHIP_NOT_A_PRAYER_REQUEST` | Praying for, or setting the outcome of, anything but a Prayer request |
| 400 | `FELLOWSHIP_INVALID_PRAYER_OUTCOME` | `outcome` is not `ongoing` or `answered`; `answer_note` with `ongoing` |
| 400 | — | Blank comment or publication `body` after trimming |
| 403 | `FELLOWSHIP_NOT_MEMBER` | Caller is not (or no longer) in this Fellowship |
| 403 | `FELLOWSHIP_PERMISSION_DENIED` | The audience is not available to the caller for this kind; publishing publicly as anyone but an Owner or Admin; editing or withdrawing someone else's publication; editing or setting an outcome after losing the right to publish there; setting someone else's outcome; hiding or pinning outside the caller's scope; reading or adding to a thread, or answering a gathering, through the own-content path; withdrawing someone else's comment |
| 404 | `FELLOWSHIP_NOT_FOUND` | The Fellowship no longer exists (mutations, and every public read) |
| 404 | `FELLOWSHIP_GROUP_NOT_FOUND` | An audience Group does not exist in this Fellowship |
| 404 | `FELLOWSHIP_PUBLICATION_NOT_FOUND` | No such publication, withdrawn, or not readable by the caller; on a public read, anything not active and public |
| 404 | `FELLOWSHIP_OCCURRENCE_NOT_FOUND` | The `original_date` is not an original occurrence under the current rules and carries no exception |
| 404 | `FELLOWSHIP_COMMENT_NOT_FOUND` | No such comment on this publication, withdrawn, or in a thread the caller may not read |
| 409 | `FELLOWSHIP_GROUP_ARCHIVED` | Publishing to, or editing, pinning, commenting on, praying for, answering, changing an occurrence or rule of, or setting the outcome of a publication addressed to, an archived Group |
| 409 | `FELLOWSHIP_PUBLICATION_HIDDEN` | Editing, pinning, commenting on, praying for, answering, changing an occurrence or rule of, or setting the outcome of a hidden publication |
| 409 | `FELLOWSHIP_CONFLICTING_GATHERING_RULE` | A rule change whose `effective_from` is on or before an existing later rule's effective date |
| 409 | `FELLOWSHIP_PRAYER_ANSWERED` | Praying for an answered Prayer request (for the first time) |
| 422 | — | Request validation (lengths, including `destination.map_url` over 2048; unknown edit, gathering, destination, or RSVP fields, including `visibility` in an edit; coordinates out of range or unpaired) |

## Not in this contract

- Recurrence other than weekly, and an occurrence end time or series end date.
- Listing who answered an RSVP, clearing an answer, closing RSVPs after the start, capacity, and an end time.
- Server-side address resolution (geocoding) and map credentials. Coordinates come only from clients today.
- Changing a publication's visibility after publishing (in either direction), public search, and Fellowship discovery (deferred; discoverability only marks eligibility).
- Public Fellowship profile pages and public comment threads. Public reads never include responses.
- Un-hiding, and reporting or hiding single comments. Reports and the platform moderation queue are in [fellowship-reports.md](fellowship-reports.md) (ROO-145).
- Editing a comment, replies, and listing who prayed.
- Notifications for new Announcements, One-time gatherings, gathering changes, comments, and prayer: [fellowship-notifications.md](fellowship-notifications.md). Posts and Shares never push.
