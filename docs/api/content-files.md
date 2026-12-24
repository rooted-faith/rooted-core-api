# Admin media library scope (ROO-373)

All routes under `/admin/api/v1/content/file` operate on `general` files. Existing permissions and response shapes are unchanged. Clients cannot choose a purpose.

| Operation | Scope |
| --- | --- |
| GET `/pages` | Lists, picker results, keyword searches, pagination totals and signed URLs exclude Feedback files. |
| GET `/summary` | Image, file and combined counts and byte totals cover general media only. |
| POST `/upload`, `/batch_upload` | General uploads can reuse only general files, including when a Feedback image has identical bytes. |
| POST `/association-preview` | Only general files linked to ordinary resources appear. |
| DELETE `/bulk` | Feedback IDs behave like unknown IDs. Mixed requests process only general files. No matching files returns HTTP 400. Files outside the configured storage or bucket are reported as failed. |

The file's stored purpose controls access even before linking or after unlinking.
General association replacement rejects the entire request for unavailable IDs or the reserved
`feedback` resource. General signing resolves the stored file before reading the URL cache.
Feedback submission is in [app-feedback.md](app-feedback.md). Authorized attachment access belongs to ROO-376.

See the [migration and rollout checklist](../migrations/roo-373-file-purpose-checklist.md).
