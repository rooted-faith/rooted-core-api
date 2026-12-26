# Daily devotion response: HTTP contract

Contract for the signed-in End user's single private saved response to a Daily lesson date (**每日靈修**; ROO-240, parent ROO-238), and for completing it together with its Encounter day (ROO-453). Design decisions live in [ADR 0013](../adr/0013-verify-write-local-date-from-timezone-header.md), [ADR 0018](../adr/0018-diary-and-daily-devotion-response-boundary.md), and [ADR 0019](../adr/0019-normalize-reflection-questions-translations-and-answers.md).

All daily-response routes require a signed-in End user (`Authorization: Bearer …`). Responses are camelCase JSON with no `data` wrapper.

## Rules

- **Required reflection answers, optional free notes.** Today's writing flow stays unchanged: every reflection prompt for that day must be answered (`reflects`, non-empty list where every answer is non-blank after trimming, matching the scheduled lesson's prompt count when a lesson is scheduled for that date), while free notes (`body`) are optional (`null` or omitted, and whitespace-only `body` is normalized to `null`). Clients must validate required `reflects` locally before calling the API; the server enforces the same rule independently (`400 LESSON_NOTE_REFLECTS_INCOMPLETE`).
- **Answers belong to questions.** Each Reflection question has an `id` that is the same in every language and on every date the Devotion is scheduled. `PUT /api/v1/devotion/notes` still takes ordered text: the nth entry of `reflects` answers the nth question of the scheduled lesson. The server stores it under that question's `id` and returns it in `answers`. `reflect` and `reflects` both follow the questions' current order. The nth question is counted in the request locale (`Accept-Language`), so send the same locale as the lesson read.
- **One canonical record per End user and date.** Writing is bound to `(user_id, date)`, not to a pooled `devotions` content row. Repeated saves on the same day update `body`, the answers, and `updatedAt` in place while keeping the same `id` and `createdAt`. Today (`GET /api/v1/devotion/today`, `GET /api/v1/devotion/lessons/{date}`), direct response reads (`GET /api/v1/devotion/notes/{date}`), Journal detail (rendered similarly to Today's saved devotion result), and Journey review all read this same canonical record.
- **Current local date only for writes.** `PUT /api/v1/devotion/notes` and the two edit routes require `X-Timezone` containing a valid IANA time zone name (for example `America/Toronto` or `Asia/Taipei`). The server converts its current UTC instant into `X-Timezone` and accepts the write only when `date` equals that local calendar date. Missing or invalid `X-Timezone` returns `400 INVALID_TIME_ZONE`. Past dates, future dates, and saves that cross midnight return `400 LESSON_NOTE_DATE_NOT_TODAY` without mutating stored data.
- **Historical responses are read-only; no individual deletion.** Past responses remain readable via `GET /api/v1/devotion/notes/{date}` and `GET /api/v1/devotion/lessons/{date}`. No `DELETE` route is exposed for daily responses (including today's): `DELETE /api/v1/devotion/notes` and `DELETE /api/v1/devotion/notes/{date}` return `405 Method Not Allowed`. Because all reflection answers are required on every save, blank replacement cannot act as an undocumented deletion path. Whole-account deletion (`DELETE /api/v1/users/me`) removes all rows in `devotion.lesson_notes` via `ON DELETE CASCADE`.
- **Completion saves both, the legacy writes neither.** `POST /api/v1/devotion/lessons/{date}/complete` saves the response and credits the Encounter day in one transaction ([ADR 0020](../adr/0020-atomic-daily-devotion-completion.md)). The two existing write APIs stay independent until clients have switched: `PUT /api/v1/devotion/notes` does not record an Encounter day, and a response is never required for `POST /api/v1/devotion/encounters`.
- **Private to the author.** Every read and write is scoped to the authenticated caller's End user. `devotion.lesson_notes` and `devotion.reflection_answers` are never exposed in Fellowship queries, group analytics, or exports. The devotion routes log only route metadata, never bodies.

## Routes

### Save or replace today's daily devotion response

```
PUT /api/v1/devotion/notes
X-Timezone: America/Toronto
```

Request body:

```json
{
  "date": "2026-09-09",
  "body": "Optional free notes.",
  "reflects": [
    "Answer to reflection prompt 1",
    "Answer to reflection prompt 2"
  ]
}
```

- `reflects`: required list of non-blank strings. Leading and trailing whitespace is trimmed from each answer. When a Daily lesson is scheduled on `date` with `N` reflection prompts (`N > 0`), `reflects` must contain exactly `N` non-blank answers.
- `body`: optional (`string | null`). Leading and trailing whitespace is trimmed; empty or whitespace-only values are normalized to `null`.
- Unknown extra fields are forbidden (`422`).

Response `200`:

```json
{
  "id": "0193…",
  "date": "2026-09-09",
  "body": "Optional free notes.",
  "reflects": [
    "Answer to reflection prompt 1",
    "Answer to reflection prompt 2"
  ],
  "answers": [
    { "questionId": "0193…a1", "answer": "Answer to reflection prompt 1" },
    { "questionId": "0193…a2", "answer": "Answer to reflection prompt 2" }
  ],
  "createdAt": "2026-09-09T14:20:00Z",
  "updatedAt": "2026-09-09T14:25:00Z"
}
```

`answers` has the same text and order as `reflects`. It is `[]` when the date has no scheduled lesson, or when the content or the response predates normalized questions (ROO-447).

### Edit one Reflection answer of today's response

```
PUT /api/v1/devotion/notes/{date}/answers/{question_id}
X-Timezone: America/Toronto
```

Request body:

```json
{ "answer": "A corrected answer" }
```

- Changes only the answer to `question_id`. The other answers, `body`, `id`, and `createdAt` stay as they are. Encounter day and streak are never touched.
- `date` must be the current local date in `X-Timezone`. This holds during the **Grace period** too: a response from an earlier date cannot be edited, even before 00:30.
- The caller must already have a response on `date` (`404 LESSON_NOTE_NOT_FOUND` otherwise). Editing never creates one.
- `question_id` must be a question of the Daily lesson scheduled on `date`, in any language (`404 REFLECTION_QUESTION_NOT_IN_LESSON` otherwise).
- The response must already hold an answer to `question_id` in `answers` (`404 REFLECTION_ANSWER_NOT_FOUND` otherwise). Editing never adds an answer. A response whose `answers` is `[]` (saved before its lesson had questions, ROO-447) cannot be edited by question: save it again with `PUT /api/v1/devotion/notes`.
- `answer` is trimmed and must not be blank or `null` (`400 LESSON_NOTE_REFLECTS_INCOMPLETE`). The key is required and no other field is allowed (`422`).
- Returns `200` with the whole `LessonNoteResponse`.

### Add, replace, or clear today's optional note

```
PUT /api/v1/devotion/notes/{date}/body
X-Timezone: America/Toronto
```

Request body:

```json
{ "body": "A new note" }
```

- Changes only `body`. The answers, Encounter day, and streak stay as they are.
- `body` is trimmed. `null`, `""`, or only whitespace clears the note. The key is required, so `{}` is a `422` and cannot clear it by accident.
- The same date, time zone, and existing-response rules as the answer edit apply.
- Returns `200` with the whole `LessonNoteResponse`.

Edits of different answers and of the note can run at the same time without overwriting each other.

### Complete a Daily devotion

```
POST /api/v1/devotion/lessons/{date}/complete
X-Timezone: America/Toronto
```

Saves the response and credits the Encounter day for `date` together: both are committed, or neither.

Request body:

```json
{
  "answers": [
    { "question_id": "0193…a1", "answer": "Answer to question 1" },
    { "question_id": "0193…a2", "answer": "Answer to question 2" }
  ],
  "body": "Optional free notes."
}
```

- `answers`: exactly one non-blank answer for each `id` in the lesson's `questions`, in any order. Answers are trimmed. Send the same `Accept-Language` as the lesson read, because the set of questions is taken in that locale.
- `body`: optional (`string | null`). Trimmed; empty or whitespace-only becomes `null`.
- Unknown fields are forbidden (`422`).

Response `200`:

```json
{
  "note": { "id": "0193…", "date": "2026-09-09", "body": "Optional free notes.", "reflects": ["…", "…"], "answers": [{ "questionId": "0193…a1", "answer": "…" }], "createdAt": "…", "updatedAt": "…" },
  "encounter": { "date": "2026-09-09", "currentStreak": 3, "longestStreak": 5, "welcomeBack": false, "message": "今日已與主相遇" },
  "alreadyCompleted": false
}
```

- **When.** `date` must be eligible, as `completion-eligibility` below decides: the current local date in `X-Timezone`, or yesterday before the deadline of a start recorded before midnight. A completion during the Grace period credits `date`, not the day it arrives.
- **Replay.** A date that already has both a response and an Encounter day is complete. Completing it again, for example after a lost response, returns `200` with `alreadyCompleted: true` and the stored response and streak, and writes nothing. Edits saved since are kept, and the day is not credited twice. This holds after the deadline too, so a client can always reconcile an uncertain completion. The answers are not validated on replay.
- **Existing writes from the legacy APIs.** If the date has an Encounter day but no response, the completion saves the response and keeps the existing credit. If it has a response but no Encounter day, the completion replaces that response with the submitted one and credits the day. Both return `alreadyCompleted: false`.
- **Streak.** `currentStreak` and `longestStreak` are counted from all Encounter days, so a late completion for yesterday joins an Encounter day already recorded for today. `currentStreak` is validated against the current local date in `X-Timezone`. `welcomeBack` is `true` when the previous Encounter day before `date` is older than the day before `date`.
- **Concurrency.** Completions and legacy Encounter writes of one reader take turns. Of several identical completions sent at once, one saves and the others return `alreadyCompleted: true`.
- Checks run in this order: `X-Timezone`, replay, eligibility, scheduled questions, answers.

### Read the caller's daily devotion response by date

```
GET /api/v1/devotion/notes/{date}
```

- `date` is an ISO calendar date (`YYYY-MM-DD`).
- Works for today and historical dates, even if no Daily lesson is scheduled on that date.
- Returns `200` with the same `LessonNoteResponse` shape (`id`, `date`, `body`, `reflects`, `answers`, `createdAt`, `updatedAt`), or `404 LESSON_NOTE_NOT_FOUND` if the caller has no response for that date.

### Start today's Daily devotion

```
POST /api/v1/devotion/lessons/{date}/start
X-Timezone: America/Toronto
```

Records that the reader began before midnight, so that they may finish during the **Grace period** ([ADR 0020](../adr/0020-atomic-daily-devotion-completion.md)). No request body. `date` must be the current local date in `X-Timezone` by the server's clock.

Response `200`:

```json
{ "date": "2026-09-09", "timeZone": "America/Toronto", "expiresAt": "2026-09-10T04:30:00Z" }
```

- `expiresAt` is 00:30 on the next day in the starting time zone. Completion must happen before that instant.
- Repeating the call returns the original `timeZone` and `expiresAt`, even from another time zone. Once that deadline has passed, a start from a zone where it is still `date` records a new one.
- The evidence lives in Redis per reader and date, holds only the zone and the deadline, and is removed at the deadline.
- Call it in the background. Writing and same-day completion do not depend on it. On `503`, retry while it is still `date`.

### Ask whether a date can still be completed

```
GET /api/v1/devotion/lessons/{date}/completion-eligibility
X-Timezone: America/Toronto
```

Response `200`:

```json
{ "date": "2026-09-09", "eligible": true, "expiresAt": "2026-09-10T04:30:00Z" }
```

| `date` | Result |
| ------ | ------ |
| Current local date in `X-Timezone` | `eligible: true`, `expiresAt: null`. Redis is not read. |
| Any other date, with a recorded start before its deadline | `eligible: true` with the deadline |
| Any other date, without a recorded start or from the deadline on | `eligible: false`, `expiresAt: null` |
| Any other date that may still be before its deadline in some time zone, while Redis is unavailable | `503 START_EVIDENCE_UNAVAILABLE`: undecided, retry |

This answers only whether time allows a first completion. It does not check that a lesson is scheduled or that a response already exists, and it never makes a saved response from an earlier date editable. `POST …/complete` applies the same rule. `PUT /api/v1/devotion/notes` and `POST /api/v1/devotion/encounters` are unchanged: they accept the current local date only.

### Embedded response on Daily lesson reads

`GET /api/v1/devotion/today?date=YYYY-MM-DD` and `GET /api/v1/devotion/lessons/{date}` return:

- For signed-in callers: `note` is either the caller's `LessonNoteResponse` (`id`, `date`, `body`, `reflects`, `answers`, `createdAt`, `updatedAt`) or `null`.
- For signed-in callers: `questions` lists the lesson's Reflection questions in the request locale, in display order. `reflect` stays as the same prompts without IDs.
- For anonymous callers: `note` is omitted and `"note"` appears in `locked`. `reflect` and `questions` are omitted too.

```json
{
  "reflect": ["What is God saying to you?", "How will you respond?"],
  "questions": [
    { "id": "0193…a1", "position": 1, "prompt": "What is God saying to you?" },
    { "id": "0193…a2", "position": 2, "prompt": "How will you respond?" }
  ]
}
```

- Match answers to questions by `id`, never by `position`. Positions ascend, can change, and can have gaps after a question is removed, so number questions by their place in the list.
- The legacy Admin translation write (`PUT …/translations/{locale}` with `reflect`) takes prompts without IDs: the nth prompt replaces the text of the nth question. Swapping two texts there rewords both questions, it does not reorder them. Editors reorder and reword by `id` through the [Admin question routes](admin-devotion-questions.md).
- `questions` is `[]` for content saved before normalized questions (ROO-447) and not saved or imported again.

## Errors

The standard error envelope: `{"detail": "…", "error_code": "…"}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `INVALID_TIME_ZONE` | Missing or invalid IANA `X-Timezone` header on any route above that requires it |
| 400 | `LESSON_NOTE_DATE_NOT_TODAY` | Request `date` does not equal the server's current date in `X-Timezone` (past, future, or after midnight) |
| 400 | `LESSON_NOTE_REFLECTS_INCOMPLETE` | `reflects` is empty, contains any null/blank answer, or does not match the scheduled Daily lesson's reflection prompt count; or an edited `answer` is null/blank; on `…/complete`, a question has no answer or a blank one |
| 400 | `REFLECTION_ANSWERS_MISMATCH` | On `…/complete`, `answers` names a question twice or a question that is not in the lesson |
| 400 | `LESSON_COMPLETION_NOT_ELIGIBLE` | On `…/complete`, `date` is not eligible (future, yesterday without a start before midnight, or from the deadline on) |
| 400 | `LESSON_START_DATE_NOT_TODAY` | `date` on `POST /api/v1/devotion/lessons/{date}/start` is not the current local date in `X-Timezone` |
| 401 | — | Missing/invalid bearer token or credential has no End user |
| 404 | `DATE_NOT_SCHEDULED` | On `…/complete`, no ready Daily lesson with Reflection questions is scheduled for `date` |
| 404 | `LESSON_NOTE_NOT_FOUND` | Caller has no saved response for `{date}` on `GET /api/v1/devotion/notes/{date}` or on an edit route |
| 404 | `REFLECTION_ANSWER_NOT_FOUND` | The caller's response on `date` has no answer to `question_id` |
| 404 | `REFLECTION_QUESTION_NOT_IN_LESSON` | `question_id` on `PUT /api/v1/devotion/notes/{date}/answers/{question_id}` is not a question of the lesson scheduled on `date` |
| 405 | — | Unsupported method such as `DELETE /api/v1/devotion/notes` or `DELETE /api/v1/devotion/notes/{date}` |
| 422 | — | Invalid JSON shape, missing `date`, or forbidden extra fields |
| 503 | `START_EVIDENCE_UNAVAILABLE` | Redis cannot record or read start evidence; retry. Completion of the current local date never needs Redis |

## Schema and migration notes

- Table: `devotion.lesson_notes` (`portal/models/devotion/devotion.py`, created by migration `b9d987b805f3`).
- Answers: `devotion.reflection_answers`, one row per response and question (ROO-447, [checklist](../migrations/roo-447-reflection-questions-checklist.md)). `lesson_notes.reflect_answers` is still written for rollback and read only when a response has no normalized answers.
- **No schema change or Alembic migration is required for ROO-240**: the existing table already provides `id`, `user_id` (`ON DELETE CASCADE`), `date`, `UniqueConstraint("user_id", "date")`, `body` (`nullable=True` for optional notes), `reflect_answers` (`JSONB NOT NULL`), `created_at`, and `updated_at`.
