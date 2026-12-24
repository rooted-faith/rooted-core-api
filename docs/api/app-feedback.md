# App feedback submission: HTTP contract

Contract for sending product feedback from the App ([spec](https://github.com/rooted-faith/rooted-core-api/issues/278), ROO-374). The App form (ROO-375) and the Admin queue (ROO-376) depend on this page. Persistence and rollout: [roo-374-app-feedback-checklist.md](../migrations/roo-374-app-feedback-checklist.md).

## Submit

`POST /api/v1/feedback`, `multipart/form-data` → `201`

Sign-in is optional. With no `Authorization` header, or one without a bearer token, the sender is a guest. An invalid or expired bearer token answers `401` and is never treated as a guest: refresh the token and retry.

| Field | Required | Rule |
| --- | --- | --- |
| `category` | yes | `problem` \| `suggestion` \| `content_error` \| `other` |
| `content` | yes | 1–2,000 characters after trimming. Characters are Unicode code points, so one emoji can count as several. |
| `email` | no | Contact email. Omitted or blank means none. The server never fills it in from the account. |
| `app_version` | yes | At most 32 characters, such as `1.2.0` |
| `build_number` | yes | At most 32 characters, such as `128` |
| `platform` | yes | `ios` \| `android` |
| `os_version` | yes | At most 64 characters |
| `device_model` | yes | At most 128 characters |
| `locale` | yes | At most 35 characters, such as `zh-TW` |
| `images` | no | Repeat the part for each image, in display order. At most three. JPEG, PNG, or WebP, at most 2 MB (2,097,152 bytes) and 2,048 px per side each. |

Unknown fields answer `422`. Do not send a user ID or name: for a signed-in sender the server records the End user ID and current display name itself. Later profile edits do not change them.

The server reads each image's type from its bytes. It ignores and does not store the file name and declared type. It does not strip EXIF, so the App must do that before upload.

```json
{"id": "019dd0c8-0000-7000-8000-000000000001", "createdAt": "2026-12-24T12:00:00Z"}
```

The App has no read route. Authorized staff can use the [Support Feedback Admin API](admin-feedback.md).

## Errors

Nothing is stored for any error below. Keep the form as entered.

| Status | `error_code` | Meaning | App action |
| --- | --- | --- | --- |
| `400` | `FEEDBACK_TOO_MANY_IMAGES` | More than three images | Remove images |
| `400` | `FEEDBACK_IMAGE_INVALID` | An image is damaged, an unsupported type, or over 2,048 px. `detail` gives its position. | Replace the image |
| `413` | `FEEDBACK_IMAGE_TOO_LARGE` | An image is over 2 MB | Compress or replace the image |
| `422` | none | A field is missing or invalid. `detail[].loc` names it. | Correct the field |
| `401` | none | Invalid or expired token | Refresh, then retry |
| `403` | none | The token belongs to another Rooted client | Sign in again |
| `429` | `FEEDBACK_DAILY_LIMIT_REACHED` | The daily limit is used up | Ask the person to try again tomorrow. Do not retry automatically. |
| `429` | none | Too many requests in a short time | Retry after a short wait |
| `503` | none | Image storage is unavailable | Offer a retry, or sending without images |
| `500` | none | Unexpected failure | Offer a retry |

The shared App build gate can also answer `426` ([app-support-policy.md](app-support-policy.md)).

**A lost response is ambiguous.** After a timeout or dropped connection the feedback may already be stored. There is no idempotency key, so a retry can create a second submission.

## Daily limit

- Signed in: 10 submissions per account. Guest: 5 per IP address. People behind one shared address share the guest limit.
- The window is the last 24 hours, not a calendar day.
- Requests refused with `400`, `401`, `403`, `413`, or `422` do not count. A submission that fails with `500` or `503` does not count either, except in rare cases: the final database commit fails, or the limiter cannot be reached to give the submission back.
- The limiter keeps the account ID or IP address in its own keys. Feedback records never hold an IP address.
