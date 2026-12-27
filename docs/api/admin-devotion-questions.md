# Admin Reflection questions and Devotion duplication: HTTP contract

Contract for editors managing a Devotion's ordered **Reflection questions** across languages and duplicating a Devotion into a new draft (ROO-449, parent ROO-446). Design decisions live in [ADR 0011](../adr/0011-devotion-pool-schedule-and-per-locale-translations.md) and [ADR 0019](../adr/0019-normalize-reflection-questions-translations-and-answers.md).

All routes are under `/admin/api/v1/content/devotions` and need an Admin bearer token. Request bodies are snake_case; responses are camelCase JSON with no `data` wrapper.

## Rules

- **One shared question list.** A Devotion owns one to three ordered questions. Each has an `id` that never changes and is the same in every language. Its wording is one prompt per locale. Position is display order only: match answers and edits by `id`.
- **Two questions by default.** `POST /devotions` creates two questions with no wording. Fill them with `PUT …/questions/{questionId}`.
- **One to three.** Adding a fourth question or removing the last one returns `409 QUESTION_COUNT_OUT_OF_RANGE`.
- **Positions stay dense.** Removing a question renumbers the rest from 1. Reordering sets positions 1..n in the order sent.
- **A question's wording is replaced as a whole.** `PUT …/questions/{questionId}` sets exactly the locales sent. A locale left out loses its prompt. Prompts are trimmed; a blank prompt is rejected with `422`.
- **Publication needs everything.** `POST …/publish` accepts only a Devotion with one to three questions, Apply and Pray in every active locale, and a nonblank prompt for every question in every active locale. Otherwise it returns `409` with every gap at once (see [Publication errors](#publication-errors)).
- **A ready Devotion stays complete.** On a `ready` Devotion, adding, rewording, or removing a question must leave it publishable. An edit that would leave a gap returns the same `409` as publication and changes nothing. Reordering never leaves a gap.
- **Reword several questions at once.** `PUT …/questions/wording` saves the wording of several questions in one request and checks completeness once, against the result. Use it when a ready Devotion gains a newly activated locale: with two or more questions, rewording one at a time always leaves the others without the new locale and returns `409` (ROO-463).
- **Protected Devotions keep their Scripture and questions.** See [Protection](#protection-of-past-and-upcoming-daily-lessons).
- **Readers' answers are kept.** A question that a reader has answered cannot be removed (`409 QUESTION_HAS_ANSWERS`).
- **Apply and Pray without touching questions.** `PUT …/translations/{locale}` without `reflect` saves only `apply` and `pray`. Sending `reflect` keeps the legacy behaviour: the nth prompt rewords the nth question for that locale. Before ROO-449 an omitted `reflect` cleared that locale's prompts.
- **Duplicate makes an independent draft.** `POST …/duplicate` copies the Scripture reference, Apply and Pray in every locale, and every question with all its prompts, in order. The copy is a `draft` with a new Devotion `id` and new question `id`s. Schedules, readers' responses, and answers are never copied. Later edits to either Devotion do not affect the other.
- **Edits take turns.** Each question write locks the Devotion, so concurrent edits apply one after another.

## Protection of past and upcoming Daily lessons

Dates are UTC calendar dates. Today is day zero. Every past date and today through day six are protected; day seven is not (ROO-455).

**Content.** A Devotion used on any protected date is protected everywhere, including its use on later dates. These changes return `409 DEVOTION_PROTECTED` and change nothing:

- the Scripture reference (`PUT /devotions/{devotionId}`)
- adding, rewording, reordering, or removing a question, including adding wording in another language
- the legacy `reflect` list (`PUT …/translations/{locale}`)

Apply and Pray stay editable. A request that sends the saved Scripture, wording, or order back unchanged is accepted, so a client may save a whole form. To revise a protected Devotion, duplicate it and edit the copy.

**Assignments** (`/admin/api/v1/content/daily-lesson-schedule/{date}`).

| Date | `POST` an empty date | `PUT` or `DELETE` an assigned date |
| --- | --- | --- |
| Past | `409 DAILY_LESSON_DATE_IN_PAST` | `409 DAILY_LESSON_DATE_IN_PAST` |
| Today through day six | allowed | `409 DAILY_LESSON_DATE_PROTECTED` |
| Day seven and later | allowed | allowed |

A `POST` to an assigned date returns `409 DAILY_LESSON_DATE_ALREADY_SCHEDULED`. A `PUT` or `DELETE` on an empty date from today on returns `404 DAILY_LESSON_SCHEDULE_NOT_FOUND`. There is no move route: moving is removing and adding, so an assignment cannot leave a protected date.

Both protection errors carry `context.protected_through`, the last protected date.

**CSV import.** `import-daily-devotions` follows the same rules with the same UTC date. A row that falls on a protected date with a Daily lesson aborts the whole batch, with or without `--replace-schedule` and in a dry run. Each `reflect_*` column holds one to three questions separated by `|`, the same number in every active language.

## Devotion detail

Every route below that returns a body returns the whole Devotion, as `GET /devotions/{devotionId}` does. `questions` is new; `translations[].reflect` remains the legacy ordered prompt list for that locale.

```json
{
  "id": "0193…d1",
  "passageStart": "JHN.3.16",
  "passageEnd": "JHN.3.18",
  "status": "draft",
  "translations": [
    { "localeId": "0193…e1", "localeCode": "en", "reflect": ["Who is God?", "How will you respond?"], "apply": "…", "pray": "…" }
  ],
  "questions": [
    {
      "id": "0193…a1",
      "position": 1,
      "translations": [
        { "localeId": "0193…e1", "localeCode": "en", "prompt": "Who is God?" },
        { "localeId": "0193…e2", "localeCode": "zh-Hant-TW", "prompt": "神是誰？" }
      ]
    },
    { "id": "0193…a2", "position": 2, "translations": [] }
  ]
}
```

Prompts are listed in the locale catalog's order. A question without wording has `translations: []`.

## Routes

| Method and path | Permission | Success |
| --- | --- | --- |
| `POST /devotions/{devotionId}/questions` | `content:devotion:update` | `201` Devotion detail |
| `PUT /devotions/{devotionId}/questions/{questionId}` | `content:devotion:update` | `200` Devotion detail |
| `PUT /devotions/{devotionId}/questions/wording` | `content:devotion:update` | `200` Devotion detail |
| `PUT /devotions/{devotionId}/questions/order` | `content:devotion:update` | `200` Devotion detail |
| `DELETE /devotions/{devotionId}/questions/{questionId}` | `content:devotion:update` | `204` |
| `POST /devotions/{devotionId}/duplicate` | `content:devotion:create` | `201` Devotion detail of the copy |

### Add or reword a question

`POST …/questions` appends a question at the end. `PUT …/questions/{questionId}` replaces that question's wording.

```json
{
  "translations": [
    { "locale_code": "en", "prompt": "What will you do today?" },
    { "locale_code": "zh-Hant-TW", "prompt": "你今天要做什麼？" }
  ]
}
```

`translations` may be empty or partial on a draft. Locale codes are matched without regard to case.

### Reword several questions

`PUT …/questions/wording` replaces the wording of every question listed, in one atomic request: either every question is saved or none is.

```json
{
  "questions": [
    {
      "question_id": "0193…a1",
      "translations": [
        { "locale_code": "en", "prompt": "Who is God?" },
        { "locale_code": "zh-Hans-CN", "prompt": "神是谁？" }
      ]
    },
    {
      "question_id": "0193…a2",
      "translations": [
        { "locale_code": "en", "prompt": "How will you respond?" },
        { "locale_code": "zh-Hans-CN", "prompt": "你会如何回应？" }
      ]
    }
  ]
}
```

- Each listed question gets exactly its `translations`, as with `PUT …/questions/{questionId}`: a locale left out loses its prompt.
- Questions not listed keep their wording. Question `id`s, positions, and readers' answers do not change.
- List at least one question, each once. A question of another Devotion returns `404 QUESTION_NOT_FOUND`.
- On a `ready` Devotion the result is checked once: a gap left anywhere returns the [publication `409`](#publication-errors) and nothing is saved. Apply and Pray in the new locale come from `PUT …/translations/{locale}`, so save them first.
- On a protected Devotion, changing any listed wording returns `409 DEVOTION_PROTECTED`.

### Reorder questions

```json
{ "question_ids": ["0193…a2", "0193…a1"] }
```

List every question of the Devotion exactly once.

## Publication errors

Publication, and an edit to a ready Devotion that would leave a gap, return `409`:

```json
{
  "detail": {
    "message": "Devotion cannot be marked ready until it has one to three questions and every active locale is complete",
    "errorCode": "TRANSLATIONS_INCOMPLETE",
    "questionCount": 2,
    "missingLocales": ["zh-Hans-CN"],
    "missingPrompts": [{ "questionId": "0193…a2", "position": 2, "missingLocales": ["en", "zh-Hans-CN"] }]
  },
  "error_code": "TRANSLATIONS_INCOMPLETE"
}
```

- `missingLocales`: active locales without Apply and Pray.
- `missingPrompts`: each question that lacks a nonblank prompt in some active locale.
- `error_code` is `QUESTION_COUNT_OUT_OF_RANGE` when `questionCount` is outside one to three, and `TRANSLATIONS_INCOMPLETE` otherwise.
- Changed from before ROO-449: publication also checks question count and prompts, `questionCount` and `missingPrompts` are new, the `message` text changed, and an out-of-range count returns `QUESTION_COUNT_OUT_OF_RANGE` instead of `TRANSLATIONS_INCOMPLETE`.

## Errors

The standard error envelope: `{"detail": "…", "error_code": "…", "context": {…}}`.

| Status | `error_code` | When |
| --- | --- | --- |
| 400 | `DUPLICATE_PROMPT_LOCALE` | The same locale appears twice in one question's `translations` |
| 400 | `DUPLICATE_QUESTION` | The same `question_id` appears twice in one wording request; `context.question_id` names it |
| 400 | `QUESTION_ORDER_MISMATCH` | `question_ids` does not list every question of the Devotion exactly once; `context.question_ids` holds the current set |
| 401 | — | Missing or invalid Admin bearer token |
| 403 | — | The Admin lacks the route's permission |
| 404 | `DEVOTION_NOT_FOUND` | Unknown Devotion |
| 404 | `QUESTION_NOT_FOUND` | The question does not belong to this Devotion |
| 404 | `LOCALE_NOT_FOUND` | Unknown `locale_code` |
| 409 | `DEVOTION_PROTECTED` | Changing the Scripture or questions of a Devotion used on a protected date |
| 409 | `QUESTION_COUNT_OUT_OF_RANGE` | Adding a fourth question, removing the last one, or publishing outside one to three |
| 409 | `QUESTION_HAS_ANSWERS` | Removing a question a reader has answered |
| 409 | `TRANSLATIONS_INCOMPLETE` | Publishing, or editing a ready Devotion, with a missing translation or prompt |
| 422 | — | Blank prompt, empty `question_ids` or `questions`, or a malformed id |

## Not covered yet

The legacy `reflect` translation write is not held to the ready-Devotion rule; it is retired after clients move to these routes. Content saved only in the legacy JSONB columns (before ROO-447) has no questions here, so its duplicate has none either; the pre-launch reset and reimport replaces that content.
