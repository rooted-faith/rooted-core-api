# Store review accounts (ROO-355)

The exception to ADR 0008 covers exactly two passwordless End users. A store code does not prove mailbox ownership. ADR 0016 still applies only to beta. The production service ignores beta flags and domain rules. No client switch, schema change or store activation ships with this change.

| Address | Server template STRING | Backend setting prefix |
| --- | --- | --- |
| apple-review@rootedfaith.app | `otp_review_apple_generation` | `REVIEW_APPLE_` |
| google-review@rootedfaith.app | `otp_review_google_generation` | `REVIEW_GOOGLE_` |

## Prepare one store at a time

1. Use explicit `ENV=prod`, separate production DB and Redis, the production signing key (no empty or default key), and the existing Firebase credentials with server template read permission on `rooted-app-prod`. Leave each generation absent or set to `0`. Never use the beta reset or sync command here.
2. Arrange operator-only mailbox access to the exact address. Check the identity inventory first. Stop on an unrecognized account, external identity link, role, password, real data or unexpected membership. For a new address use ordinary emailed OTP to create a verified End user. Record the canonical lowercase UUID of its **auth.user** credential from the operator's read-only account lookup. Do not substitute the app.user ID returned by member login.
3. Use a separate operator-controlled synthetic End user per store as Owner. Create one private Fellowship per store with no real members, pending applications or public content. Record the Fellowship UUID. Keep the reviewer a Member so account deletion remains available. Never promote, transfer ownership, publish publicly or reuse these spaces.
4. Set the prefix plus `AUTH_ID` and `FELLOWSHIP_ID` to those UUIDs across all workers. Keep pins even when disabled. Check both pairs are distinct. From the Owner issue a direct invitation privately, join with the reviewer after covenant acceptance, then revoke the invitation. Skip if already joined. Confirm exactly the Owner and the reviewer are present. The pins prevent cross-boundary admission and reviewer-created Fellowships.
5. As the reviewer create a [Diary](../api/journal-diaries.md) titled “Practice walk” with body “I noticed the trees today” and a [Personal prayer](../api/journal-prayers.md) titled “Practice gratitude” with body “Help me notice small acts of kindness”. As Owner create an internal Fellowship post “Welcome to practice” and a synthetic Prayer request “For patience this week”. Check existing titles first and fill only missing items. Never copy private content into the Fellowship. Use separate sessions and no real names, contacts, meeting links or device subscriptions.
6. Generate an independent random six ASCII digit string per store in the server secret manager. Preserve leading zeros. Exclude the beta default, any configured beta code and the other store's code. Inject as `REVIEW_APPLE_CODE` or `REVIEW_GOOGLE_CODE` into backend workers only. Never enter secrets in Remote Config, shell history, logs, analytics, issues, screenshots or client settings.
7. After operator approval, publish a new positive generation (1–9 digits, no leading zero) for this store in **Server** Remote Config. Keep a record of used generations and never reuse one. The API fetches on request and verification with a five-second timeout and no cached grant. Missing, malformed, disabled or unavailable configuration falls back to email on request and rejects outstanding fixed verification.

## Rotation, rollback and recovery

- Revoke by publishing `0` for only the affected store. Verify email mode and rejection of the previous challenge. Rotate by replacing that secret on all workers while disabled and publishing a never-used generation. Reusing a generation with the same code could revive an unspent challenge within its TTL. Do not change the other store.
- For rollback disable both, remove code secrets and retain isolation pins. Revocation stops new review logins. It does not invalidate existing sessions. For a compromised session deactivate the credential and revoke sessions through account operations. Before reverting to a build without isolation, disable accounts, revoke sessions and invitations and wait out the access token and OTP lifetimes.
- After deletion disable the generation and confirm the old credential is gone. Leave deletion and cascades intact. Repeat setup with ordinary mailbox OTP, a **new** auth ID, fresh secret and new generation. Reuse only a verified synthetic Owner-only Fellowship or start a fresh one. Update the pins before inviting. Recreate samples from this guide, never restore deleted rows. Verify old tokens and challenges fail.

## Before submission

Run separately on the Apple and Google release builds with production API access. Allow for the configured OTP quota between checks.

- [ ] Request by email, confirm `fixed` without email delivery, enter the store's code and confirm member login. Sign out and repeat with a fresh request.
- [ ] Check diary, prayer and internal content, no other store data, no real participants and no Admin access. Verify an outside invitation is denied.
- [ ] Verify replay, expiry, wrong-store code and retry without a new request fail. Check request throttling. Verify an ordinary operator mailbox gets email.
- [ ] Confirm disabling one generation blocks its pending verification and leaves the other store functional. Reactivate with a new generation and retest. Check redacted telemetry without recording codes.
- [ ] Confirm any deletion drill has been recovered. Distribute only the appropriate credential through that store's private review channel. Submission is a separate operator action.
