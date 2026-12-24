# Support Feedback Admin API

Portal contract for [ROO-376](https://github.com/rooted-faith/rooted-core-api/issues/283). Guests and End users send [App feedback](app-feedback.md) separately from Fellowship Reports.

## Before rollout

1. Confirm the [App feedback migration](../migrations/roo-374-app-feedback-checklist.md) and [private R2 configuration](../operations/cloudflare-r2.md) in each environment. Keep query strings out of proxy and access logs because searches may include contact details.
2. Run `uv run python -m portal.cli.main sync-rbac` before enabling the queue. The [insert-only sync](../operations/rbac-sync.md) fills missing permissions and grants them to `admin`. Review existing grants because the resource already existed. Grant custom roles only the permissions they need.
3. Verify a reviewer can read a submission and open its private previews. Give editors both read and update to let them inspect and edit in Portal.

All routes require an Admin bearer token. A general file permission grants no access. The API reserves `support:feedback:create` and `support:feedback:delete` without routes.

| Method and path | Required permission | Success |
| --- | --- | --- |
| `GET /admin/api/v1/support/feedback` | `support:feedback:read` | 200 page |
| `GET /admin/api/v1/support/feedback/{feedback_id}` | `support:feedback:read` | 200 detail |
| `PATCH /admin/api/v1/support/feedback/{feedback_id}` | `support:feedback:update` | 204 empty body |

The API returns `401` without a valid Admin sign-in, `403` for insufficient permissions, `404` for an unknown submission and `422` for invalid input. Both GET responses use `Cache-Control: private, no-store`.

## Search

All query parameters are optional. Filters apply together before pagination. The queue sorts by submission time descending, then UUID descending.

| Parameter | Meaning |
| --- | --- |
| `keyword` | Trimmed, case-insensitive literal substring of content, submitted email or display name. Blank matches everything. |
| `category` | `problem`, `suggestion`, `content_error` or `other` |
| `status` | `new`, `in_progress`, `resolved` or `closed` |
| `page` | Zero-based, default 0 |
| `page_size` | 1–100, default 20 |

```json
{
  "items": [{
    "id": "019dd0c8-0000-7000-8000-000000000001",
    "category": "problem",
    "status": "new",
    "content": "The reader closes when I change chapters.",
    "userName": null,
    "email": null,
    "createdAt": "2026-12-24T12:00:00Z",
    "updatedAt": "2026-12-24T12:00:00Z"
  }],
  "page": 0,
  "pageSize": 20,
  "total": 1,
  "totalPages": 1
}
```

## Detail

The response contains all fields of one queue item plus these fields at the same level.

```json
{
  "userId": null,
  "appVersion": "1.2.0",
  "buildNumber": "128",
  "platform": "ios",
  "osVersion": "18",
  "deviceModel": "iPhone",
  "locale": "zh-TW",
  "internalNote": null,
  "updatedBy": null,
  "attachments": [{"signedUrl": "https://example.invalid/preview"}]
}
```

Identity and device fields are submission snapshots. Guests have null `userId` and `userName`. A missing email stays null. Platform is `ios` or `android`.

Display attachments in array order. Only uploaded, private App files linked to this submission with feedback purpose qualify. Missing or ambiguous associations are excluded. The array is empty when there are no eligible images. Each signed R2 URL expires after 300 seconds. Treat it as a secret. If signing fails, that entry has `signedUrl: null`. Keep the text visible and fetch detail again to refresh previews.

## Update

Send one or both fields. Omitted fields keep their values. Use any queue status, including `new` to reopen. Explicit `null` clears `internal_note` and is invalid for `status`. Empty objects and unknown fields are rejected.

```json
{"status": "in_progress", "internal_note": "Reproduced on iOS."}
```

On success, fetch detail again with read permission. Each edit replaces `updatedBy` with the acting Admin User ID and `updatedAt` with the server timestamp. Initially `updatedBy` is null and `updatedAt` equals `createdAt`. The API keeps only the latest values and sends no notifications.
