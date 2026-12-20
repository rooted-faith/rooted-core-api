# Sharing Redis DB 0

All cache and limiter keys start with `rooted:<ENV>:`, independent of the display name. This isolates keys only. Memory, eviction, latency and outages remain shared. Use separate infrastructure if either environment needs stronger isolation.

## Cut over STG first

1. Keep PROD off the shared instance. Inventory every API replica, worker and CLI using Redis. Set explicit `ENV=stg`, `REDIS_DB=0` and `RATE_LIMITER_REDIS_DB=0`. Use a path-free `REDIS_URL` without a DB query parameter, since URL selection can override both DB arguments. Local development defaults to `dev`. Only lowercase `dev`, `test`, `stg` and `prod` are accepted.
2. Schedule a sign-in reset. Stop traffic and drain all old writers before switching. The new namespace cannot see previous revocations. **Before serving requests**, replace `JWT_SECRET_KEY` on all issuers and verifiers with a fresh environment-specific secret, retire the old key and revoke outstanding refresh families in that environment's PostgreSQL `auth.refresh_token` using the approved session-revocation procedure. Verify no active pre-switch refresh tokens remain. Block rollout if either step is incomplete. Never mix versions or reuse signing keys between environments.
3. Start the new version behind restricted traffic. Users must sign in again and request fresh OTPs. Old member refresh bindings are unavailable. Admin permissions must repopulate at login. Quotas restart and caches warm on demand. Never copy, read through to, or purge legacy keys. Let TTLs expire. Leave persistent legacy data untouched.
4. Check that pre-switch access tokens (including a revoked sample), refresh tokens and OTPs fail. Verify fresh sign-in, refresh and logout, then verify the logged-out token fails. Use incremental SCAN with MATCH `rooted:stg:*` and TTL on controlled test keys in DB 0. Avoid logging identifiers or values. Verify settings invalidation and an HTTP 429 after exhausting a test quota.
5. Only after STG passes, repeat for PROD with `ENV=prod`, separate PostgreSQL and signing credentials, and the same DB settings. Check `rooted:prod:*` and confirm the same test identifier has independent quotas and invalidation. Admit traffic only after verification.

## Rollback

Drain the affected environment. Prefer a build retaining the namespace. For an unscoped build provision an empty dedicated Redis instance before starting it. Never point it at shared or stale legacy data. Repeat signing-key replacement, refresh revocation and verification on every namespace change, including a return to the scoped build. Never restore retired secrets. Leave the other environment and all shared data intact.
