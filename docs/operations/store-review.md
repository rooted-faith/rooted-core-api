# Store review accounts (ROO-355)

The exception to ADR 0008 covers exactly two passwordless End users. A store code does not prove mailbox ownership. ADR 0016 still applies only to beta. The production service ignores beta flags and domain rules. No client switch, schema change or store activation ships with this change.

| Address | Server template STRING | Backend setting prefix |
| --- | --- | --- |
| apple-review@rootedfaith.app | `otp_review_apple_generation` | `REVIEW_APPLE_` |
| google-review@rootedfaith.app | `otp_review_google_generation` | `REVIEW_GOOGLE_` |

## Provision with the CLI

Use explicit `ENV=prod`, the production DB and Redis, the production signing key (no empty or default key), and the existing Firebase credentials with server template read permission on `rooted-app-prod`. Confirm the database target separately. The CLI validates the service account locally and does not contact Firebase. Leave the selected generation absent or set to `0`. Reserve the two mailboxes for operators. Never use the beta reset or sync command here.

Run from the API deployment with an active English Bible 111 catalog entry. Preview executes the same database operations as apply and rolls them back. Only apply prints persistent IDs.

```bash
uv run python -m portal.cli.main provision-review-accounts
uv run python -m portal.cli.main provision-review-accounts --apply
```

- Both stores run in one transaction by default. Use `--store apple` or `--store google` to limit either command to one store.
- Each reviewer gets a verified passwordless credential, an End user with English Bible preferences, a diary entry and a personal prayer. Each private Fellowship has a separate inactive synthetic Owner under `example.invalid`, an internal post and an internal Prayer request. The two synthetic memberships start with the covenant accepted. No invitations, mailbox access or outbound notifications are needed.
- Copy the four printed `REVIEW_*_AUTH_ID` and `REVIEW_*_FELLOWSHIP_ID` values into backend configuration on every worker. Keep pins even while disabled. The credential UUID differs from the End user UUID.
- An unchanged pair keeps its data and IDs. Reruns do not overwrite or replenish edited or removed entries. The command refuses unrecognized accounts, including manually created reviewers, privileged credentials, identity links and unexpected memberships. Inspect conflicts manually. Never repurpose an existing account or edit its marker to pass validation.
- Check that only the synthetic Owner and reviewer are present. Never use real data, promote the reviewer, transfer ownership or publish publicly.

## Configure and activate each store

1. Generate an independent random six ASCII digit string per store in the server secret manager. Preserve leading zeros. Exclude the beta default, any configured beta code and the other store's code. Inject as `REVIEW_APPLE_CODE` or `REVIEW_GOOGLE_CODE` into backend workers only. Never enter secrets in Remote Config, shell history, logs, analytics, issues, screenshots or client settings.
2. After operator approval, publish a new positive generation (1–9 digits, no leading zero) for this store in **Server** Remote Config. Keep a record of used generations and never reuse one. The API fetches on request and verification with a five-second timeout and no cached grant. Missing, malformed, disabled or unavailable configuration falls back to email on request and rejects outstanding fixed verification.

## Rotation, rollback and recovery

- Revoke by publishing `0` for only the affected store. Verify email mode and rejection of the previous challenge. Rotate by replacing that secret on all workers while disabled and publishing a never-used generation. Reusing a generation with the same code could revive an unspent challenge within its TTL. Do not change the other store.
- For rollback disable both, remove code secrets and retain isolation pins. Revocation stops new review logins. It does not invalidate existing sessions. For a compromised session deactivate the credential and revoke sessions through account operations. Before reverting to a build without isolation, disable accounts, revoke sessions and invitations and wait out the access token and OTP lifetimes.
- After deletion disable the affected generation and confirm the old credential is gone. Preview and apply again for just the affected store. For Apple use `uv run python -m portal.cli.main provision-review-accounts --store apple --apply`. The CLI checks the original Owner and private Fellowship, creates a fresh reviewer and seeds new private samples. Update the Auth ID on all workers, rotate the secret and use a new generation. Never restore deleted rows. Verify old tokens and challenges fail.

## Before submission

Run separately on the Apple and Google release builds with production API access. Allow for the configured OTP quota between checks.

- [ ] Request by email, confirm `fixed` without email delivery, enter the store's code and confirm member login. Sign out and repeat with a fresh request.
- [ ] Check diary, prayer and internal content, no other store data, no real participants and no Admin access. Verify an outside invitation is denied.
- [ ] Verify replay, expiry, wrong-store code and retry without a new request fail. Check request throttling. Verify an ordinary operator mailbox gets email.
- [ ] Confirm disabling one generation blocks its pending verification and leaves the other store functional. Reactivate with a new generation and retest. Check redacted telemetry without recording codes.
- [ ] Confirm any deletion drill has been recovered. Distribute only the appropriate credential through that store's private review channel. Submission is a separate operator action.
