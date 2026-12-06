# Test passcodes: operation and beta smoke test

How to run the testing exception in [ADR 0016](../adr/0016-beta-fixed-otp-with-firebase-remote-config.md).

A test passcode **does not prove that the person owns the mailbox**. Anyone who knows the passcode can sign in as any allowlisted email. Allowlist only dedicated test accounts and domains that hold no private personal data.

## When a test passcode applies

All of these must hold. Otherwise the backend emails a random code.

1. `ENV` is set to exactly `dev` or `stg`. Never `prod`, any other value, or unset.
2. The Firebase credentials belong to project `rooted-app-dev`.
3. The policy was loaded less than 60 seconds ago and is valid.
4. `otp_test_mode_enabled` is `true`.
5. The email matches `otp_test_allowlist`.

Clients cannot ask for a mode. The OTP request response reports the selected one as `deliveryMode`: `email` or `fixed`.

## Fixed `test.local` validation exception

Ordinary End-user OTP validation uses `EmailStr`, which rejects reserved `.local` domains. To make the ten fixed manual-testing identities usable without weakening normal email validation or ADR 0008 / ADR 0016 boundaries, `POST /api/v1/auth/otp` and `POST /api/v1/auth/otp/verify` include a narrow validation exception:

- **Allowed identities:** only the exact ten addresses `test001@test.local` through `test010@test.local` (surrounding whitespace trimmed, matched case-insensitively).
- **Allowed environments:** only when `ENV` is explicitly set to `dev` or `stg`. Production (`ENV=prod`), missing `ENV`, and unrecognized values reject these addresses with `422`.
- **Policy still governs sign-in:** passing input validation does **not** authorize fixed-code login. All ADR 0016 gates (`ENV`, Firebase project `rooted-app-dev`, fresh valid Server template, `otp_test_mode_enabled`, and `otp_test_allowlist`), request-before-verify, expiry, rate limits, and single-use consumption still apply.
- **Unchanged surfaces:** other reserved-domain addresses (including `test000@test.local`, `test011@test.local`, and arbitrary `test.local` addresses), ordinary email validation, ordinary email-OTP flows, and Admin sign-in validation remain unchanged.

## Resetting the ten fixed test End users

```bash
uv run python -m portal.cli.main reset-test-end-users
```

This command prepares exactly `test001@test.local` through `test010@test.local` (`Test User 01` through `Test User 10`) in the configured database, then clears their outstanding OTP challenges in Redis.

### Required preflight guards & defaults

- **`ENV`:** must be explicitly set to `dev` or `stg` (never `prod`, unset, or unknown).
- **Firebase credentials:** must be configured and belong to project `rooted-app-dev`.
- **Active Bible catalog:** Traditional Chinese Bible version `1392` must already be present and active in `bible.versions` (the command does not create catalog data).
- **No Admin collision:** if any of the ten addresses belongs to an Admin User identity (`is_admin`, `is_superuser`, any `auth.user_role`, or a non-null `password_hash`), the entire batch is rejected before any writes.

### Provisioned state

- Missing identities are created; existing identities are hard-deleted and recreated with **new** `auth.user.id` and `app.user.id` values in one database transaction.
- Provisioned with Traditional Chinese locale defaults (selecting Bible version `1392`, no stored UI-language preference per ADR 0009), no password, no Admin privileges, no social Identity links, and no sample content.
- Existing refresh tokens are removed with the old credentials, old access tokens no longer resolve to a live `auth.user`, and outstanding OTP challenges for the ten emails are cleared after commit.

### Destructive scope (including shared content)

This operational reset is intentionally separate from ordinary self-requested Account deletion (whose Owner-blocking and Announcement/Gathering retention rules remain unchanged):

- **Owned Fellowships:** every Fellowship owned by any of the ten old test End users — including attributable already-dissolved Fellowships — is dissolved and **physically purged** along with its Groups, invitations, applications, reentry restrictions, publications of every kind, audience rows, comments, prayers, gatherings, RSVPs, care records, notification preferences, and reports, **including shared contributions from other members inside those owned Fellowships**. Other members' Auth credentials, End-user identities, private data, and unrelated memberships survive (with their `primary_fellowship_id` cleared if it pointed to a purged Fellowship).
- **Non-owned Fellowships:** the ten targets' memberships, publications of every kind (including Announcements and Gatherings), comments, prayers, RSVPs, invitations they issued, reports they filed, applications, care records, and notification preferences are removed. Dependent contributions by other users on those removed publications cascade with the parent. Unrelated Fellowships and other members' identities/private data are preserved, and existing Awaiting Group Leader behavior is retained if a removed test user was a Group's last leader.

### Remote Config scope & failure behavior

- This command **does not** modify or publish Firebase Remote Config (`otp_test_mode_enabled` / `otp_test_allowlist`). Fixed-code eligibility must be configured separately until the Remote Config synchronization step is added.
- Any preflight or database error rolls back the entire database transaction and leaves existing rows untouched.
- If clearing Redis OTP challenges fails after the database transaction commits, the command exits nonzero and reports both the committed new IDs and the OTP cleanup failure without claiming a database rollback.

## Settings

| Setting | Where | Default |
| --- | --- | --- |
| `otp_test_mode_enabled` | Firebase console, project `rooted-app-dev`, Remote Config, **Server** template, Boolean | `false` |
| `otp_test_allowlist` | Same template, JSON | `[]` |
| `OTP_FIXED_CODE` | Backend environment variable | built-in `123456` |

Use the **Server** template, not the Client template. The backend's service account needs permission to read it.

`OTP_FIXED_CODE` has a different failure behavior from the remote settings:

- Missing or malformed `OTP_FIXED_CODE` (anything but six ASCII digits): the built-in default passcode is used, and a warning is logged without any passcode.
- Missing, malformed, or expired remote policy: email mode.

### Allowlist

```json
[
  "tester@example.com",
  "*@test.example.com",
  "*@*.example.com"
]
```

| Rule | Covers | Does not cover |
| --- | --- | --- |
| `tester@example.com` | that email only | `tester+qa@example.com` |
| `*@test.example.com` | every email on that domain | `alice@a.test.example.com` |
| `*@*.example.com` | every email on any subdomain, at any depth | `alice@example.com` |

Case and surrounding whitespace are ignored. **One invalid rule disables the whole list.** Wildcards other than these three forms, regular expressions, non-ASCII characters, and rules covering a whole top-level domain (`*@*.com`) are invalid.

## Timing

- **Remote changes** are observed within about 60 seconds. Each instance refreshes separately.
- **Withdrawal** (disabled, removed from the list, policy unusable): once observed, outstanding fixed-code challenges that are no longer permitted are removed. The tester must request again. Re-enabling does not revive them.
- **Changing `OTP_FIXED_CODE`** takes effect when the backend restarts. Challenges issued with the old code are rejected.
- **Emailed codes** keep their original expiry through all of these changes.
- **Signed-in sessions** are not affected.

## Turning it on

1. Deploy this backend and the compatible Flutter app first.
2. Set `otp_test_allowlist`, check it, and publish.
3. Set `otp_test_mode_enabled` to `true` and publish.

To turn it off, set `otp_test_mode_enabled` to `false` and publish.

## Recovery

Look for these warnings in the backend log. They never contain codes, credentials, or allowlist entries.

| Log message | What to check |
| --- | --- |
| `Firebase credentials are not configured` | Credential file or `FIREBASE_CREDENTIALS_PATH` |
| `Firebase credentials belong to a project without test passcodes` | Credentials are not for `rooted-app-dev` |
| `Test passcode policy could not be loaded: <ErrorType>` | Network, service-account permission, or whether a Server template is published |
| `otp_test_mode_enabled is not a boolean` | Flag value |
| `otp_test_allowlist is not a JSON array of strings` / `contains an unsupported rule` | Allowlist value |
| `OTP_FIXED_CODE is not set` / `is not six ASCII digits` | Override; the default passcode is in use |

`Test passcode policy could not be applied: <ErrorType>` means Redis was unavailable while withdrawing challenges. The next successful refresh withdraws all fixed-code challenges, so testers may need to request again.

After the cause is fixed, a failed load is retried on demand after 10 seconds, and a loaded but invalid template after 60 seconds. No restart is needed, except for credential or environment changes.

If email mode returns `503`, check `RESEND_API_KEY` and Resend. Without a key, email mode fails in every environment, including local development.

## Beta smoke test

Run on the isolated beta deployment (`ENV=stg`). Automated tests use a fake Firebase and fake mail transport, so only this procedure verifies live permissions, refresh timing, mail delivery, and isolation. Record date, environment, version, and result for each step.

1. **Baseline:** flag `false`. Request a code for an allowlisted email. Expect `deliveryMode: email` and a delivered email.
2. **Enable:** publish the flag as `true`. Within 60 seconds an allowlisted request returns `fixed` and no email arrives. Sign in with the test passcode, with both a new and an existing test identity.
3. **Non-matching email:** request for an email outside the list. Expect `email`, a delivered email, and the test passcode rejected.
4. **One-time use:** verify the same challenge twice. Expect the second attempt to be rejected.
5. **Emailed code preserved:** with the flag `false`, request a code by email. Enable the flag, wait 60 seconds, and redeem the emailed code. Expect success.
6. **Withdrawal:** request a fixed challenge, then disable the flag. After 60 seconds, try to verify: rejected. Re-enable, wait 60 seconds, and try the same challenge again: rejected. Request again: works. Repeat by removing the email from the list instead.
7. **Invalid list:** add `"*"` to the list. Within 60 seconds requests return `email`. Restore the list and confirm recovery.
8. **Unavailable policy:** remove the service account's Remote Config permission. Within 60 seconds requests return `email` and the load warning is logged. Restore it and confirm recovery.
9. **Multiple instances:** with at least two instances, repeat steps 2 and 6 and send several requests. Expect every instance to agree after 60 seconds.
10. **Isolation:** confirm that beta and production use different databases and different Redis stores, and that production has `ENV=prod` and Firebase project `rooted-app-prod`. On production, request for an allowlisted email: expect `email`.
11. **Push:** send a test push on beta. Expect it to be delivered as before.

### Live verification record

Not performed yet. Record results on the ticket or here when the environments are available.
