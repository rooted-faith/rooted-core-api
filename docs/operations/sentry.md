# Sentry errors and traces

Each environment has its own settings. Nothing is sent while `SENTRY_URL` is empty, which is the default for local runs. Automated tests always clear it.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SENTRY_URL` | empty | Project DSN. Empty turns all reporting off. |
| `SENTRY_TRACES_SAMPLE_RATE` | `0` | Share of requests traced, from `0` to `1`. Any other value stops startup. |
| `SENTRY_TRACE_PROPAGATION_ORIGINS` | empty | Comma-separated Rooted origins that may receive trace headers, such as `https://api.example.com`. A malformed origin stops startup. |

- Errors are reported at any sampling rate, including `0`.
- `/healthz` is never traced. An unexpected error in it is still reported.
- The sampling rate also applies to requests that arrive with their own `sentry-trace` header. The caller cannot force a trace.
- An outbound HTTP call always appears in the trace. Its destination receives trace headers only when its whole origin (scheme, host, and port) is listed.
- List an origin only if it does not redirect elsewhere. `httpx` copies the headers to the redirect target when a client follows redirects.

## What a trace contains

`@distributed_trace()` from `portal.libs.decorators.sentry_tracer` adds one span for the function. PostgreSQL, Redis, and outbound HTTP calls inside it become its children. Outside a request trace the function runs normally and nothing is sent.

Errors and traces go through the same scrubbing policy in `portal/libs/sentry/scrubbing.py`. A failed span records the exception type in `exception.type` and its text in `Exception`. The text is replaced with a fixed summary when the error, one behind it, or the calling code comes from journal, devotion, or fellowship code, or from a library that quotes stored or submitted values.

## Production sampling rate

Start production with `SENTRY_TRACES_SAMPLE_RATE=0.2`. Errors are reported at any rate, but only a sampled request has a trace to open from its Issue.

The Developer plan includes 5,000,000 spans and 5,000 errors a month, shared by every environment. The subscription page shows larger totals until the Business trial ends on 2026-12-30. Do not plan around those.

The estimate rests on a single App session in staging, which used 515 spans over 28 requests (details below). It includes no Admin traffic. That gives:

| Rate | Sessions a month within 5,000,000 spans | Sessions a day |
| --- | --- | --- |
| `1` | 9,700 | 320 |
| `0.5` | 19,400 | 650 |
| `0.2` | 48,500 | 1,600 |

Production traffic is not known yet, so `0.2` is chosen for headroom: a busy launch, sessions longer than the one measured, and staging at `1` all draw on the same quota. It still traces one request in five.

Check **Settings > Subscription > Spans** one week after production is enabled, then monthly. The total includes staging. Raise the rate if the projected month is under 1,000,000 spans. Lower it if the projection is over 4,000,000.

## Staging verification, 2026-12-16 (ROO-333)

| Item | Value |
| --- | --- |
| Environment | `STG`, `https://api-stg.rootedfaith.app` |
| Image | `stg.261216.1` (commit `9993441`) |
| `SENTRY_TRACES_SAMPLE_RATE` | `1` |
| `SENTRY_TRACE_PROPAGATION_ORIGINS` | unset |
| Issue | `ROOTED-CORE-API-A`, event `39c834c003d14e969d3b2a98a8342b45` |
| Trace | `64989dff216243d9a39ed57cb9cf7f27` |

The controlled request was one `POST /api/v1/auth/otp` for a synthetic `example.com` address, which Resend rejects with HTTP 422. The API answered with its usual 503. To repeat it, send the `X-App-Platform` and `X-App-Build` headers, and allow about two minutes for Sentry to show the result.

- **One occurrence:** the Issue held one event, tagged `failure: otp_delivery`.
- **Linked:** the event and the trace share the trace ID, and the trace lists the Issue.
- **Timing:** the trace has 16 spans. `AppAuthService.request_otp` took 310 ms, of which the call to Resend took 292 ms. Its Redis calls are also children of that span.
- **Scrubbed:** the request carried synthetic markers in the email, an extra body field, the query string, a cookie, and an API key header. None appears in the event JSON, in the descriptions of the 16 spans, or in the attributes of the eight spans that handle request data. The attributes of the other eight, which read App support and locale settings, were not opened. The passcode is random, so it could not be searched for. Redis receives only its hash, and that argument reads `[Filtered]`.

Sentry adds a coarse location to each event. It matches the API host rather than the caller: requests that the platform makes at startup show the same city. No IP address is stored.

Spans per request after the same deployment. The first row is one person using the App. The other rows also include the verifier's own `curl` requests. Names are as Sentry shows them, without the `/api` mount prefix.

| Request | Spans |
| --- | --- |
| App session, 28 requests | 515 in total, mean 18, median 16, maximum 63 |
| `/v1/devotion/today` | 20 to 26 cached, 63 to 65 uncached |
| `/v1/bible/versions/{bible_version_id}/passages` | 16 to 22 cached, 62 uncached |
| `/v1/bible/books/{book_id}/chapters/{chapter}` | 19 cached, 48 uncached |
| `/v1/fellowships/{fellowship_id}/publications` | 19 to 21 |
| `/v1/auth/refresh` | 21 |
| `/v1/journal/timeline` | 16 to 17 |
| `/v1/app-support/policy` | 15 |
| Rejected before the route (401) | 9 |
