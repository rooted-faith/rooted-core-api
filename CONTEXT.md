# Rooted Core API — Domain Context

Backend for **Rooted（扎根 · 與神同行）**: a quiet Christian mobile web app for daily Scripture devotion, private journal, and small-group fellowship — not a social feed or church ERP.

Source of truth for product scope: `rooted-docs/docs/product/prd.md` (v1.0). This file captures **ubiquitous language** for engineering and agents.

## Product constraints agents must respect

1. **Today devotion is primary; fellowship is secondary.** Opening the app meets Scripture first, not a timeline.
2. **Walking with God > task completion.** Completing a day is an **Encounter day** (「今日已與主相遇」) — not “check-in success” or streak shaming.
3. **No public square:** no likes, follows, leaderboards, or algorithmic discovery in v1.
4. **Journal stays private:** journal entries, personal prayers, and private lesson notes never surface to groups or analytics content pipelines.
5. **Small groups only:** target size 4–15; covenant before full fellowship features.
6. **Licensed Scripture:** only public-domain or properly licensed translations in production (e.g. YouVersion CCBT `1392` under the Platform license). Do not ship NIV/ESV without rights.

---

## Language

### Devotion

**Devotion (靈修篇章)**:
An authored Scripture reference, one to three **Reflection questions**, an application, and a prayer. A Devotion becomes ready when all active languages are complete. Scheduling a ready Devotion for a date makes it a **Daily lesson**.
_Avoid_: calling an unscheduled piece a "daily lesson", storing the Scripture text on it (it holds a **Passage** reference; the text comes from the reader's **Bible version**), one row carrying all locales in JSONB, a hardcoded list of supported languages

**Daily lesson (日課)**:
A **Devotion** scheduled onto one calendar date — what the End user meets when they open Today. Identified by its date, not by a position in a course. The backend decides it; the End user never chooses it and the client never resolves it from a bundled catalog. A date with no scheduled Daily lesson is an operational gap that surfaces as an error, never as silently substituted content.
_Avoid_: generic "content item", feed post, "day N of a series", letting the client pick the day's lesson, auto-filling an unscheduled date from the pool

**Protected date**:
A past date, or one of the seven dates starting today, by the UTC calendar. A **Daily lesson** already scheduled on it cannot be replaced or removed, and its **Devotion** keeps its Scripture and **Reflection questions** wherever else it is scheduled. An empty date from today on can still be filled.
_Avoid_: the reader's local date, locking the application or prayer, treating an empty date in the window as closed

**Devotion translation**:
The application and prayer of a **Devotion** in one language. Each **Reflection question** has its own translation in that language. Readers receive the complete lesson in their language, with Scripture from their selected **Bible version**.
_Avoid_: JSONB multi-locale columns, falling back to another locale at read time, treating a missing translation as a runtime concern rather than a publishing gate, hardcoding the language list in devotion code, hanging the rule on the catalog's `is_default` flag (it governs unrelated admin-console behaviour)

**Reflection question (反思問題)**:
One ordered prompt belonging to a **Devotion**. Its translations express the same question across languages.

**Reflection answer (反思回答)**:
A reader’s private answer to one **Reflection question** for a specific **Daily lesson** date.

**Grace period (跨日寬限期)**:
A reader who started before local midnight may finish that lesson until 00:30 in the starting time zone. The original lesson date receives credit. This window excludes new starts for yesterday and edits to completed responses.

**Encounter day (相遇日)**:
A signed-in reader’s personal record of completing a **Daily devotion response** for one lesson date. Each date counts once toward the reader’s spiritual rhythm, including a completion during the **Grace period**.
_Avoid_: Amen (the word is a response of assent, not a completion; product copy now says 「今日已與主相遇」), Walk day (「同行」 already names the shepherd's pastoral view), check-in, backfill/make-up days, publicly comparable streaks

**Encounter streak**:
How many consecutive dates an End user has an **Encounter day** for, shown only to that person. The **longest** streak is stored (it only ever grows, and only on a write); the **current** streak is stored alongside the last encounter date but must be re-validated against the reader's local date on every read — an untouched stored "current streak" silently rots the moment a day is missed, because nothing writes on the day someone stops.
_Avoid_: trusting a stored current-streak value without date validation, exposing either number to other members, "streak broken" copy

**Daily devotion response (每日靈修; legacy term: Lesson note)**:
A signed-in reader’s single private response to a **Daily lesson**, created in Today and visible in Journal. Completion requires a nonblank **Reflection answer** for every question. Free notes are optional. The reader can edit the response only on its local lesson date. The **Grace period** applies to initial completion only. Individual responses cannot be deleted.
_Avoid_: 靈修紀錄, 靈修回應 as the record name, a second Journal copy, Bible-reader notes, allowing incomplete reflection answers on save, treating account deletion as forbidden

---

### Bible

**Bible version**:
A translation catalog entry for one published edition (e.g. YouVersion `1392` / CCBT 2023). Its immutable YouVersion Bible id is the stable public identifier used by End-user Preferences; Rooted's database UUID is internal. The **Bible index** is stored up front; verse bodies are filled when someone actually reads that chapter. Text storage is separate from devotion editorial content.
_Avoid_: bundling licensed NIV/ESV without rights, treating a new publisher revision as an in-place edit of the same catalog row when YouVersion issues a new bible id, pre-crawling every verse body into the catalog

**Bible index**:
The address tree of one **Bible version** — books, chapters, and verse identifiers — without Scripture text. Enough to list books, open a chapter picker, and validate a **Passage** reference such as `JHN.3.16`.
_Avoid_: Passage (that is the served text plus its address), storing verse bodies in the index, calling the index "Sync"

**Passage**:
Addressable Scripture text (book, chapter, verse range) for a version — served to reader and devotion surfaces. The Devotion row holds only the address (`passage_start` / `passage_end`); the text comes from the reader's **Bible version** when they actually read. A filled verse is an ordered list of lines (heading, paragraph, poetry line); a paragraph may split into inline fragments. Searchable Scripture for that verse is the concatenated body without **Heading** or **Footnote**.
_Avoid_: duplicating passage blobs inside every lesson row when normalized design exists, sending YouVersion HTML to the App, indexing footnotes or headings as if they were verse text

**Paragraph boundary**:
Where the publisher starts a new block (paragraph, poetry line, or **Heading**) in a **Bible version**. Recorded on each line of a filled verse; independent of verse numbers, so a paragraph may span verses and a verse may span paragraphs. Chapters filled before boundaries were recorded are **legacy** until refilled.
_Avoid_: inferring it from punctuation, verse rows, or a change of **Scripture style**

**Heading**:
Publisher section title inside a **Bible version** (a **Scripture style** such as `s1` / `ms` / `cl`). A Psalm superscription (`d`), or any other block before the chapter's first verse, is also a Heading. May sit before a verse or in the middle of that verse's body. It is not Scripture text and not a **Passage** address.
_Avoid_: treating it as the verse's only title field, assuming it always precedes the next verse number

**Footnote**:
Publisher annotation attached as an inline fragment inside verse text or a **Heading** (YouVersion `yv-n`, usually type `f` or `x`) — explanation, alternate rendering, or cross-reference. Distinct from a **Lesson note**.
_Avoid_: Note (unqualified), Lesson note, embedding YouVersion HTML in the App

**Scripture style**:
The publisher class on a line or inline fragment (`s1`, `q1`, `nd`, `wj`, `pn`, Footnote kinds, …). Fill stores the class as given. The App's first known set is Heading styles, poetry lines, Footnote, divine name (`nd`), words of Jesus (`wj`), and proper names (`pn`); anything else is stored and shown as ordinary text until a presentation is decided.
_Avoid_: dropping unknown classes at fill time, copying YouVersion HTML/CSS into the App, treating every class as a new domain entity

**Bookmark**:
An End user's private saving of an individual Scripture verse within a specific **Bible version**, with an optional snippet, to return to for personal reading. A Bookmark may coexist with a **Verse highlight** on that verse in the same version and syncs with the account in v1.
_Avoid_: treating bookmarks as group-visible, carrying a bookmark into another Bible version

**Verse highlight**:
An End user's private colored marking of an individual Scripture verse within a specific **Bible version** to emphasize it while reading. Each verse in that version has at most one highlight color, independent of its **Bookmark**.
_Avoid_: partial-text marking, multi-verse selection, treating highlights as group-visible, carrying a highlight into another Bible version

---

### Journal

**Journal (日誌)**:
The private collection of an End user's **Diary entries**, **Daily devotion responses**, **Personal prayers**, and **Journey review**.
_Avoid_: a fellowship feed, using 日誌 and 日記 interchangeably

**Diary entry (日記; legacy term: Journal entry)**:
An End user's independent private writing with a required title, required body, and a chosen date of today or earlier; it may be edited or deleted by its author.
_Avoid_: 生活紀錄, typed reflection/confession categories, an untitled entry using its first line as its title, a Daily devotion response

**Personal prayer (個人禱告)**:
A private prayer matter with an original title and body, dated followups, and recorded status changes; distinct from a fellowship **Prayer request**.
_Avoid_: a group prayer-wall item, treating the latest followup as a replacement for the original matter

**Prayer followup (禱告近況)**:
A dated personal update attached to a **Personal prayer**; its author may edit or delete that update without removing the prayer or its other history.
_Avoid_: a fellowship comment, a prayer status change

**Personal prayer status (個人禱告狀態)**:
The author's current description of a prayer matter: ongoing (持續禱告), answered (已蒙應允), or released (已交託); answered and released matters may return to ongoing.
_Avoid_: archived as an outcome, equating released with answered, assuming answered or released is irreversible

**Prayer status change (禱告狀態變更)**:
A dated transition between **Personal prayer statuses**, optionally accompanied by the author's explanation; it remains part of the prayer's history rather than an editable followup.
_Avoid_: silently overwriting the current status without retaining its transition, editing or deleting an individual status event

**Prayer archive (禱告封存)**:
A reversible, read-only resting state for a **Personal prayer**, separate from its outcome; restoring the prayer preserves its prior status and history.
_Avoid_: deletion, answered, released, continuing to add or edit content while archived

**Journey review (歷程回顧)**:
A private reading view of an existing week's or month's diary entries, daily devotion responses, and prayer progress, grouped by those three sources.
_Avoid_: a new required reflection record, a statistics dashboard, an AI-generated interpretation, treating archive/restore administration as prayer progress

**Writing draft (書寫草稿)**:
An End user's unfinished private writing that has not been submitted as a saved record; retaining a daily response draft past its date does not make that response writable again.
_Avoid_: a saved diary or response, an Encounter day, an automatically submitted offline write

**Memory card (背經卡; removed from the current Journal design)**:
A legacy private verse-memorization aid, outside the agreed Journal scope.
_Avoid_: reintroducing it as a Journal category or review section

**Privacy wall**:
The separation that keeps diary entries, daily devotion responses, and personal prayers private to their author, outside fellowship content and group analytics.
_Avoid_: automatically publishing personal writing, copying private content into group exports

---

### Fellowship

**Fellowship (團契)**:
An invitation-based community of people who already know one another, sharing prayer, devotional insights, and fellowship life. A Fellowship may contain **Groups**.
_Avoid_: using Group as a synonym, public social feed, church ERP

**Group (小組)**:
A subgroup within a **Fellowship**, with a **Group Leader** who leads that subgroup.
_Avoid_: using Fellowship as a synonym, independent fellowship, chat channel

**Group reorganization (小組重組)**:
Establishing new Groups for a new membership arrangement, followed by authorized archival of the old Groups. Old Groups and their publications retain their identity rather than being repurposed as the new Groups.
_Avoid_: reusing an old Group's identity for a newly organized Group, automatically moving old publications into a new audience

**Archived Group (已封存小組)**:
A former Group retained for its historical publications after active participation has ended. It accepts no new publications and does not transfer its content to replacement Groups.
_Avoid_: deleting group history, treating an archive as permission to broaden readership

**Group Leader (小組長)**:
A person who leads a **Group** within a **Fellowship**.
_Avoid_: treating every fellowship administrator as a Group Leader

**Awaiting Group Leader (待指派小組長)**:
A Group temporarily without a Group Leader after its last Group Leader deletes their account. The Group is retained while an Owner or Admin arranges a replacement.
_Avoid_: treating account deletion as automatic Group archival or dissolution, applying this exception to ordinary departure or role changes

**Primary Fellowship (主要團契)**:
The Fellowship an End user chooses to see whenever they enter the Fellowship tab. Browsing a different Fellowship does not itself change this preference.
_Avoid_: last-viewed Fellowship, automatically replacing the preference when switching Fellowships

**Post (貼文)**:
A contribution about fellowship life, activities, or general conversation, distinct from a devotional **Share**. A Post may be explicitly published for public reading; prayer requests and devotional Shares remain internal.
_Avoid_: treating every fellowship content type as a Post, conflating with private journal writing

**Announcement (公告)**:
Important information published by an Owner or Admin to any **Content audience**, or by a Group Leader to their own Group. Only Announcements are pinned, within the same management scope that may publish them.
_Avoid_: treating a pinned Post as an Announcement, letting Members publish Announcements

**Withdrawal (撤回)**:
An author's removal of their own publication. Nobody reads it afterwards. The author may withdraw while still a Fellowship member, including after a Group transfer or archive.
_Avoid_: managers withdrawing another author's content, treating withdrawal as an answered Prayer request

**Hiding (隱藏)**:
A Fellowship manager's moderation of a whole publication without rewriting it. Owners and Admins may hide anything in their Fellowship; a Group Leader only publications addressed solely to their own Group and reports anything wider. A platform Admin User may also hide a reported publication from the moderation queue. The author and Owners/Admins still see a hidden publication.
_Avoid_: editing another author's text, per-Group hiding of a multi-Group publication

**Member care (成員關懷)**:
Intentional care for a fellowship member, initiated by that member or identified manually by an Owner, Admin, or Group Leader. A need for care is not inferred from devotion counts or App activity.
_Avoid_: Walk together (同行, an unclear feature name), spiritual performance assessment, automatic inactivity-based care labels

**Notification preference (通知偏好)**:
One End user's push choices for one Fellowship: a switch per notification category their current role receives, plus a pause for all push from that Fellowship. Every switch starts on. Pausing never limits access. It is separate from OS push permission and the device-local daily devotional reminder.
_Avoid_: one account-wide notification setting, an inbox or read/unread state, treating pause as leaving or muting content

**Regular gathering (固定聚會)**:
A recurring fellowship or group gathering held at an established time. It does not require attendance responses.
_Avoid_: treating each recurrence as a separate attendance invitation

**One-time gathering or activity (一次性聚會／活動)**:
A fellowship or group event scheduled for a particular date and time, with attendance responses available to members.
_Avoid_: applying its attendance-response flow to every Regular gathering

**Gathering occurrence (聚會場次)**:
One week of a Regular gathering, identified by its **original** local calendar date under the rule that produced it. Moving that week to another date keeps the same original-date identity.
_Avoid_: treating a rescheduled week as a new publication or a new identity

**Occurrence exception (場次例外)**:
An explicit one-off change to a single Regular gathering occurrence: reschedule, format/location change, or cancellation. Explicit **restore** removes the exception. Later dated rule changes must not silently overwrite exceptions; previews list them.
_Avoid_: silently dropping exceptions when the weekly rule changes

**Dated rule version (生效日規則)**:
A new fixed weekly arrangement for a Regular gathering from an inclusive local **effective date** onward. Earlier dates keep earlier arrangements. Conflicting future effective dates are refused.
_Avoid_: rewriting the series-starting weekday/time in place once dated versions exist

**Gathering rule (聚會規則)**:
A Regular gathering's weekly arrangement as readers see it: the series-starting arrangement or a dated rule version. The rule **in force** is the one whose effective date is the latest on or before today in the gathering's time zone; the series-starting one has no effective date. Reads show the rule in force and every later one.
_Avoid_: deriving the rule in force from occurrences, or reading the series-starting arrangement as the current one

**Gathering format (聚會形式)**:
Whether a gathering takes place in person, online, or as a hybrid of both. A hybrid gathering offers both a physical location and an online meeting link.
_Avoid_: making a physical address and an online meeting link mutually exclusive for hybrid gatherings

**Attendance response (RSVP, 出席回覆)**:
A member's answer to a One-time gathering or activity: attending, uncertain, or unavailable. Each person has one current answer, and a new answer replaces it. It belongs to the membership it was given under, so leaving and rejoining does not bring it back. In code and the API it is called an RSVP.
_Avoid_: offering RSVPs for Regular gatherings or their occurrence exceptions, listing who answered

**Gathering destination (聚會地點)**:
The physical place of an in-person or hybrid gathering, given in exactly one of two ways. An **address** is readable text (with an optional venue name) that members copy or hand to a navigation App of their choice. A **map link** is a display name plus the organizer's original Google Maps or Apple Maps share link, which members open as given; it has no address. Every platform shows the same destination. An occurrence may expose an effective destination/link after an exception.
_Avoid_: inventing an address for a map link, resolving an address or a map link into coordinates, mixing the online meeting link into the destination

**Covenant**:
Explicit acceptance of fellowship norms before full participation, including respect for others and protection of private prayer and sharing content.
_Avoid_: skipping covenant for “faster onboarding” on real groups

**Membership**:
An End user's participation in a **Fellowship** or one of its **Groups**. Fellowship roles use the terms Owner, Admin, Group Leader, and Member; these are distinct from the platform's **Admin User**.
_Avoid_: conflating fellowship administration with platform administration

**Content audience**:
The intended readers of a published fellowship item: the whole **Fellowship**, one **Group**, or several selected Groups within that Fellowship. Owner and Admin roles can read all published content within their Fellowship; private journal writing remains outside this audience model.
_Avoid_: treating a multi-group audience as public publication, automatically sharing private writing

**Public publication (公開發布)**:
A Fellowship-wide Post, Announcement, or Gathering that an Owner or Admin chose, when publishing it, to make readable by anyone, signed in or not. Anonymous readers get a **reduced representation**: the text, author display name, and a Gathering's arrangement (but not its online join link), without comments, prayer, attendance, audience, or member data. Reading publicly grants no interaction. Visibility is fixed at publication: reaching the public with existing content means publishing anew.
_Avoid_: treating "public" as a Content audience, converting an existing or Group-restricted publication to public, public Prayer requests or Shares

**Fellowship discoverability**:
A Fellowship's public/private classification, determining whether it may appear in future search. It does not determine whether individual content items are publicly readable.
_Avoid_: interpreting a public Fellowship as making all its content public, interpreting a private Fellowship as forbidding explicitly public content

**Fellowship invitation**:
An invitation to join a Fellowship, shareable as a link or QR code, with direct admission or approval required. It does not assign a Group; administrators arrange Group membership after admission.
_Avoid_: group-specific invitation, treating a QR code as a different admission policy from its corresponding link

**Permanent invitation**:
A Fellowship invitation without a time-based expiry. Each Fellowship can have one active permanent invitation for direct admission and one for approval. Revocation frees that policy's place for a new invitation; it never restores the old invitation.
_Avoid_: a single shared allowance across both admission policies, interpreting permanent as irrevocable

**Invitation usage count**:
The cumulative number of successful admissions attributed to an invitation. Direct admission counts when membership is established; approval counts when approval establishes membership. Opening a link, scanning a QR code, submitting an application, and rejection do not count. Departure does not subtract a successful admission.
_Avoid_: link views, pending applications, current member count

**Admission policy**:
A per-invitation choice: **direct** admission joins the invitee at once; **approval** queues a **Membership application** for an Owner or Admin. Validity (7 days by default, 30 days, or permanent) is chosen separately.
_Avoid_: a Fellowship-wide admission setting, treating validity as part of the policy

**Membership application (入團申請)**:
An invitee's request to join through an approval invitation, with the Covenant already accepted. Pending until an Owner or Admin approves or rejects it, or the applicant withdraws it; capacity is checked at approval, not at submission. One pending application per person per Fellowship. An applicant may **dismiss** a rejected result from their own list; the application stays rejected for Owners and Admins.
_Avoid_: "application" for the software layer or the App, checking capacity when applying, confusing an applicant withdrawing their application with **Withdrawal** of a publication, confusing dismissing a result with a platform review dismissing a **Report**

**Unassigned Member (未分組成員)**:
A Fellowship Member with no Group. Every admission and every rejoining starts here; administrators assign Groups afterwards.
_Avoid_: treating unassigned as an error state, restoring a former Group on rejoining

**Reentry restriction**:
A block placed by administrative removal that stops the person joining or applying through any invitation until an Owner or Admin lifts it. Voluntary departure creates none.
_Avoid_: blocking voluntary leavers, letting a direct invitation bypass it

**Prayer request (代禱事項)**:
A prayer need explicitly published to a chosen internal **Content audience**, like a Post. Others in the audience may mark **prayed** and leave an **Encouragement**. Never published for public reading.
_Avoid_: DM, chat message, conflating with **Personal prayer**

**Prayed (代禱)**:
A person's acknowledgement that they prayed for a **Prayer request**. Counted once per person per request, however often they tap or retry; who prayed is not listed.
_Avoid_: a like or reaction count that grows with repeated taps

**Answered (蒙應允)**:
The outcome an author gives their own **Prayer request**, optionally with a note on what happened. The request stays readable; it no longer takes new prayer. Distinct from **Withdrawal**, which removes the request.
_Avoid_: treating withdrawal as answered, letting someone else mark another person's request answered

**Comment (留言)**:
A short, flat response to one publication, readable by that publication's current audience only. The author may withdraw it. An author who keeps their own publication after a transfer does not keep its comment thread.
_Avoid_: nested replies, carrying comments into a wider audience

**Encouragement (鼓勵)**:
A **Comment** on a **Prayer request**: the same contract, named for its purpose.

**Share (亮光)**:
An explicitly published devotional insight or faith response for a chosen internal **Content audience**, optionally associated with a **Daily lesson**. Unlike a **Post**, a Share is never published for public reading.
_Avoid_: auto-posting journal or notes

**Demo group**:
Sample fellowship for preview — must be labeled or isolated from real church groups in production (PRD §11.4).

**Weekly invite**:
A per-group, per-End-user flag that the member joined that group’s weekly invite rhythm — synced with the account, not a chat message.
_Avoid_: treating it as a Prayer request or Share

---

### Auth & platform

**End user**:
The product identity of someone using the Rooted app — anonymous for read-only devotion/bible where allowed, or authenticated for sync and fellowship. Stored as `app.user` with its own UUID and FK to the auth credential (`auth.user`); created only when the person uses the app as a member (a pure **Admin User** need not have one). Presentation fields such as display name live under **Preferences** (`app.user_preferences`). Future product FKs (journal, groups, …) target `app.user.id`, not `auth.user.id`.
_Avoid_: Member (as the identity noun — that word belongs to **Membership** roles), conflating with **Admin User**, using `auth.user.id` as the product member FK

**Preferences**:
End-user settings and presentation defaults (display name, theme, font scale, Bible version's YouVersion Bible id, stage, reminder, week start) — distinct from auth credentials, from **Admin User** profile fields, and from the End user identity key. On End-user provisioning, `bible_version` is non-null and derives from the request `Accept-Language`: NIV `111` for English or a missing/unsupported language, CCBT `1392` for Traditional Chinese, and CCB `36` for Simplified Chinese. Includes **week start** (`sunday` | `monday`, default `sunday`) — which day the Today screen's weekly rhythm bar begins on; a personal habit that follows the account across devices, unlike language. Does **not** hold UI language: the App always follows the device's system language and never lets the End user override it in-app (ADR 0009).
_Avoid_: Admin User profile fields, burying prefs inside fellowship or journal rows, a stored `locale` column keyed to the account (language is per-device, not a synced account preference — see **Device**)

**Account deletion (刪除帳號)**:
An End user's permanent, self-requested removal of their own **End user**. Personal contributions and private data are deleted (Posts, Shares, Prayer requests, comments, prayers, RSVPs, memberships, care, Preferences, journals, Devices). Fellowship Announcements and Gatherings are retained with unchanged audiences and no author, shown as a deleted account ("此帳號已刪除"). An Owner must first transfer or dissolve each owned Fellowship; a last Group Leader may delete, leaving the Group **Awaiting Group Leader**. A credential that is also an **Admin User** identity survives.
_Avoid_: soft-deleting or "deactivating" the End user, transferring personal publications to the Fellowship, conflating with the admin console's recoverable Admin User deletion

**Admin User**:
Staff account using the **admin** API (`/admin`) for RBAC, content, and moderation — distinct from Fellowship roles (Owner, Admin, Group Leader, Member) and from **End user**. May share the same auth credential as an End user when one person holds both capacities. Signs in with that **Auth credential** via password and/or an **Identity link**; an Identity-provider sign-in alone never creates an Admin User.
_Avoid_: Operator, treating Membership role as admin, auto-provisioning staff from Google/Apple alone

**Auth credential**:
The sign-in subject in `auth.user`, always identified by a required email, with optional password and zero or more **Identity links**. An **End user** and an **Admin User** may share one credential; product data hangs off **End user**, not off this row. Phone number is not part of this credential.
_Avoid_: Account (ambiguous), conflating with **End user** / `app.user`, phone-as-login-id

**One-time passcode (OTP)**:
A short-lived numeric code emailed to a person to authenticate an **End user** — the sole first-party (non-Identity-provider) sign-in path (ADR 0008). Stored ephemerally (e.g. Redis TTL) keyed to the request, never on **Auth credential** or **Identity link** rows.
_Avoid_: Magic link (superseded by ADR 0008), treating an OTP as a persisted/product-facing entity, phone-delivered OTP (phone is not a Rooted credential identifier)

**Test passcode**:
An internally shared numeric sign-in code for dedicated test **End user** identities in Rooted's isolated beta environment. Unlike an email-delivered **OTP**, it does not prove ownership of a mailbox, even though first use creates the same **Auth credential** and **End user** as an emailed passcode (ADR 0016).
_Avoid_: treating it as evidence of verified mailbox ownership, using personal accounts as shared test identities

**Identity provider**:
A known external sign-in source (e.g. Google, Apple) registered in the auth catalog — not the person’s account at that vendor, and not an OAuth token. **Google** is used for both **Admin User** and **End user** sign-in; **Apple** is End-user-only — never for the admin console (ADR 0008). Microsoft is not a Rooted Identity provider.
_Avoid_: Social network, OAuth client, treating a free-form string as the provider without a catalog entry, Microsoft Entra as an in-scope provider, Apple sign-in for Admin Users

**Identity link**:
A durable binding from an **Identity provider** subject (and optional provider tenant) to one **Auth credential**. One credential may have many links across providers; at most one active link per credential per provider; each provider subject binds to at most one credential. Used to recognize the same person on later sign-ins — not an OAuth token store and not a product profile. For **Google**, the provider subject is the account’s stable IdP user id (same across Rooted’s different OAuth clients such as admin console vs the app); Rooted does **not** create one Google Identity link per client application. For **End user** sign-in via Google or Apple (ADR 0008), a first successful Identity-provider sign-in may create the Auth credential and End user; for **Admin User** sign-in it only binds to an already-admin credential, and only via **Google** in the admin console. A first Admin Google success that matches by verified email creates the link; later sign-ins resolve primarily by provider subject.
_Avoid_: OAuth session, social account, third-party login (as the noun for the row), storing provider access/refresh tokens as the purpose of this concept, matching Admin sign-in by email alone after a link exists, Admin Apple Identity links as a product path, one Google Identity link per OAuth client id

**Report (檢舉)**:
A Member's confidential flag on one Fellowship publication they can read, with a reason code, sent to the platform moderation queue (ROO-145). The author and Fellowship managers never learn who reported or that a report exists. A report alone never hides, deletes, or suspends anything; a platform Admin User reviews it and either dismisses it or hides the whole publication.
_Avoid_: a Fellowship-App review queue, automatic action after N reports, reporting your own publication (withdraw it; after rejoining, earlier publications are no longer your own), Fellowship roles granting platform review

**App feedback (意見回饋)**:
A private message about the product itself, sent from the App by a guest or an **End user**, with a category, optional contact email, App and device details, and up to three images (ROO-374). The sender's ID and display name are snapshots taken at submission, and the record is kept indefinitely, even after account deletion. Only the platform support queue shows it.
_Avoid_: **Report** (that flags a Fellowship publication for moderation), Contact Us (general correspondence by email), filling a cleared contact email from the account, reusing its images as general media

**Sync**:
Client ↔ server reconciliation for v1 accounts — not a second product surface; respects journal privacy rules on server.

---

### Push notifications

**Device**:
An app installation instance identified by a client-generated `device_key`, holding at most one push token and platform, and optionally linked to the **End user** currently signed in on it (nullable — overwritten on sign-in, cleared on sign-out). Exists independently of authentication: registered on first app launch, before any account exists, so an anonymous install can hold a Device row with no End user attached. Also carries that install's last-known system locale (ADR 0009) — the source of truth for "what language should this device's push copy be in", since **Preferences** no longer holds one.
_Avoid_: conflating with **End user** identity; assuming a Device belongs permanently to one account (a shared or re-logged-in device may change hands); Device Token (the token is a field on Device, not a separate concept); treating Device locale as an editable product preference (it's a passive snapshot, not user-facing)

**Notification**:
A single push-worthy event addressed to one **End user** (e.g. someone prayed for their prayer request). Delivered by fanning out to every active **Device** linked to that End user at send time.
_Avoid_: conflating with the client-local daily reminder (`Preferences.reminder_enabled`/`reminder_time`), which never touches this concept — that reminder fires from an on-device schedule, not a server Notification row

**Notification delivery**:
One attempt to deliver a **Notification** to one specific **Device** — records success/failure and error detail. The basis for deactivating a Device whose token has permanently failed, so it stops being targeted by future Notifications.
_Avoid_: a per-End-user read/unread inbox (not yet modeled — future work)

---

## Version map (API relevance)

| Phase | Backend focus                                      |
| ----- | -------------------------------------------------- |
| v0    | Client-local; minimal API                          |
| v1    | Accounts, sync, real groups, moderation, content   |
| v2    | Store packaging (Capacitor) — same API             |
| v3    | Church/content platform extensions — future ADRs   |

---

## Related documentation

| Document | Location |
| -------- | -------- |
| PRD | `rooted-docs/docs/product/prd.md` |
| API spec | `rooted-docs/docs/backend/api-specification.md` |
| Database design | `rooted-docs/docs/backend/database-design.md` |
| ADRs | `docs/adr/` (identity storage: ADR 0005; Admin Google: ADR 0006; direct FCM push: ADR 0007; End-user OTP/Google/Apple sign-in: ADR 0008; language follows device: ADR 0009; calendar Daily lesson & no series: ADR 0010; Devotion pool + schedule + per-locale translations: ADR 0011; Encounter streak storage: ADR 0012; date-locked writes: ADR 0013; Bible index + read-time fill: ADR 0014) |
