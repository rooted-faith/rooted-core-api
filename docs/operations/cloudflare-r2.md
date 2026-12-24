# Private file storage on Cloudflare R2

Provision a private bucket for each environment before enabling uploads.

| ENV | R2_BUCKET | General files | Feedback |
| --- | --- | --- | --- |
| dev | rooted-dev | files/ | feedback/ |
| stg | rooted-stg | files/ | feedback/ |
| prod | rooted-prod | files/ | feedback/ |

1. Keep public access disabled, including r2.dev and custom domains. Create a separate Object Read & Write token scoped to each environment's bucket.
2. Set `R2_ENDPOINT_URL` to the bucket's HTTPS S3 API endpoint without the bucket path. Set `R2_BUCKET` as above. Inject `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` from the environment's secret store. Never commit credentials or log signed URLs. Keep SDK wire logging disabled.
3. Set `R2_FILES_PREFIX` and `R2_FEEDBACK_PREFIX` to separate, non-overlapping paths. Each provider exposes its prefix without a trailing slash. Pass the complete prefixed object key to each operation.
4. Leave `STORAGE_BACKEND=azure_blob` to keep general media on Azure. The separate `ContentContainer.feedback_storage` provider always uses R2. Use `STORAGE_BACKEND=r2` for general media only on a fresh deployment or after migrating existing objects and file metadata and clearing cached URLs. Changing the selector does not migrate data.

Issue a URL only after checking authorization and attachment ownership. A signed GET URL is a bearer credential for at most 300 seconds. Use a smaller positive `SIGNED_URL_EXPIRY_SECONDS` for shorter general media access. Uploads use `private, no-store`.

Before rollout, test with a disposable object in each target bucket. Confirm anonymous GET fails, a fresh signed GET succeeds, the same URL fails after expiry, and the object is inaccessible after deletion. Keep test URLs out of logs and tickets.

See [Cloudflare's boto3 example](https://developers.cloudflare.com/r2/examples/aws/boto3/) and [presigned URLs](https://developers.cloudflare.com/r2/api/s3/presigned-urls/).
