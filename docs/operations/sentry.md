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
