# Fellowship invitation management revision

Accepted product direction on 2026-12-02, under ROO-122. **Shipped in rooted-core-api by ROO-221** (App adoption is ROO-222). Canonical UI: `rooted_flutter/docs/prototypes/app.prototype.html?view=invitations`. Wire summary also lives in [Fellowship admission](fellowship-admission.md).

## Product rules

- Owners/Admins create invitations by choosing `admission_policy` (`approval` or `direct`) and `validity` (`7d`, `30d`, or `permanent`, default `7d`). No invitation name is requested or required.
- List only active invitations, newest first. Expired/revoked links are absent, not disabled cards. The empty state applies when no active invitations remain. Invalid links still produce the established invitee errors; hiding a card does not erase its record or pending applications.
- Each Fellowship can have **one active permanent invitation per admission policy**: one approval and one direct, independently. Finite invitations do not use either allowance. Revocation releases that policy's allowance and leaves the old token invalid.
- If the selected policy already has a permanent invitation, disable the Permanent option, explain why, and offer View existing invitation. Switching policy reevaluates the allowance; clear an ineligible permanent selection to the default seven-day validity. Recheck at submission; UI disabling is not the enforcement boundary.
- Cards show admission policy, expiry, creator and creation time, with a small, regular-weight usage count at the bottom right and ellipsis actions. Do not show copy-link or QR-sharing buttons on the list/detail. Existing native QR/deep-link admission is retained.
- Usage counts successful admissions, not link views, QR scans, pending/rejected/cancelled applications, denied joins, retries, or already-member responses. Direct admission increments on committed membership creation; approval increments on committed membership creation attributed to the application's invitation. A pending application may still be approved after expiry/revocation under the existing contract, and its successful admission still counts against its originating invitation. Leaving does not decrement the count; a later successful rejoin is another admission.
- Existing authorization, Covenant, membership capacity, reentry restrictions, unassigned admission, deletion retention, and application lifecycle rules remain.

## Target HTTP representation

Existing endpoint paths and no-wrapper conventions remain. All management responses use this representation; invitee previews do not expose creator metadata or usage counts.

```json
{
  "id": "0193f0a0-0000-7000-8000-c00000000001",
  "fellowshipId": "0193f0a0-0000-7000-8000-f00000000001",
  "token": "demo-approval",
  "admissionPolicy": "approval",
  "validity": "permanent",
  "status": "active",
  "expiresAt": null,
  "revokedAt": null,
  "createdAt": "2026-12-02T14:18:00Z",
  "creator": {"userId": "0193f0a0-0000-7000-8000-a00000000001", "displayName": "Grace"},
  "usageCount": 0
}
```

- `creator.userId` is nullable for deleted/legacy authors; `creator.displayName` is nullable when unavailable. Render a localized deleted-account/unavailable-creator label, never fabricate a person. Follow the existing account-deletion retention policy rather than retaining deleted identity data.
- `usageCount` is a nonnegative integer, initialized at zero for new invitations, and never decreases. Do not derive it from current members or application submission totals.
- `POST /api/v1/fellowships/{id}/invitations` accepts `{"admission_policy":"approval","validity":"permanent"}` and returns `200` with the representation above. Omitted `validity` means `7d`. Missing `name` is valid. Existing clients may still send a valid legacy `name`; compatibility support can retain that stored value/response field during transition, but new clients neither send nor display it. Do not drop the existing name column as part of this redesign.
- `GET /api/v1/fellowships/{id}/invitations` returns `200 {"items":[Invitation,...]}` with active records only, evaluated using the server clock. No inactive-management-history UI or endpoint is added.
- Revoke remains idempotent and returns the revoked representation with the retained `usageCount`; the next active-list read omits it.
- Duplicate permanent creation returns `409` with `error_code: "FELLOWSHIP_PERMANENT_INVITATION_EXISTS"`. The App refreshes invitations and offers the existing link, preserving the draft's policy/finite validity choices.
- The server serializes competing creations for the same Fellowship/policy; concurrent direct and approval permanent creation may both succeed, while two for the same policy may not. Failed admissions, transaction rollbacks, duplicate requests, and repeated approval cannot inflate the counter. Count increment and membership creation commit atomically.

Representative request/response scenarios for client fake repositories: [fixtures](fixtures/fellowship-invitation-management-revision.json). App UI can proceed against these fixtures in parallel with API implementation; real integration waits for the backend and any operator-applied persistence changes.

## Persistence and delivery boundary

The implementation ticket must assess counter persistence, concurrency enforcement, and the source invitation for successful admissions. Before rollout, inventory existing permanent duplicates per Fellowship/policy and explicitly resolve them; do not silently revoke distributed links. Determine whether historical successful admissions are reconstructible, record the supported counting start/backfill policy, and never manufacture historical totals from active membership counts. This historical-data assessment is a rollout prerequisite, not evidence already gathered.

Provide ORM/schema/checklist changes and real PostgreSQL concurrency verification where required. Agents must not edit `alembic/versions/`; human-authored/applied migrations remain a separate operator action. Existing named-invitation migration evidence is retained. No production Flutter/API/database implementation or deployment is implied by this document or the HTML prototype.

## Verification seams

- API: HTTP boundary with real application services for missing-name creation, role checks, active filtering at expiry boundaries, creator deletion fallback, permanent conflicts/revocation/recreation, and direct/approved usage updates. Use real PostgreSQL for competing permanent creates and atomic admission/counter rollback/idempotency.
- App: assembled App with real router/BLoC and controlled repositories/platform dependencies. Cover the two independent policy allowances, stale conflict recovery, finite validity choices, revoke/recreate, zero/large counts, missing creators, active-only/empty states, and failed saves preserving drafts.
- Validate iOS native shared sheet navigation, older-iOS presentation, Android Material 3, dark appearance, system text sizes, accessible ellipsis labels, and native QR/deep-link entry separately on devices. The HTML cannot establish these results.
