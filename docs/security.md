# Security and Trust Boundaries

This document describes what AI-BI protects and what remains outside its
boundary. It is a portfolio application, not a hardened multi-tenant service.

## Data privacy

- Runtime POS data passes through `modules/privacy.py` before it is cached or
  returned by the dashboard. Transaction, payment, member, staff, store, and
  card identifiers become stable synthetic labels.
- Product names and business measures are intentionally preserved so analysis
  remains meaningful.
- Bundled prewarmed Parquet files are sanitized snapshots. They should still be
  reviewed before publishing a new dataset.
- `.gitignore` excludes local databases, environment files, and exported
  spreadsheets. Secrets must stay in environment variables.
- Synthetic demo data is generated separately by
  `data/mock/generate_mock_data.py`; it is not a runtime fallback for the live
  dashboard.

Identifier replacement is not a complete anonymization program. It does not
provide k-anonymity, differential privacy, retention enforcement, or a
secret-scanning gate.

## Code execution

The current assistant does not generate or execute Python or SQL. The model can
only call:

- `fetch_pospal_data`, which reads dashboard data through the existing data
  layer; and
- `run_analysis`, which dispatches to six pre-written functions.

There is no `exec()`, `eval()`, dynamic import, shell command, or SQL string from
model output. The previous Streamlit generated-code path is not present in this
repository.

## HTTP boundary

### Local server

- Binds to `127.0.0.1` by default.
- Has no end-user login or TLS. Run it only on a trusted machine.
- Request bodies are limited by `MAX_REQUEST_BODY_BYTES`; oversized requests get
  HTTP 413 before the body is read.
- Invalid JSON gets HTTP 400.
- Static files are resolved and checked with `Path.relative_to()` against
  `web_dashboard/`, so sibling files such as `web_dashboard_server.py` cannot be
  served through `..` traversal.
- The dashboard cache entry table is bounded by
  `POSPAL_DASHBOARD_CACHE_MAX_ENTRIES` (default 32). Cache keys include an
  arbitrary date range, so without a bound a crafted query stream would grow
  process memory indefinitely.
- AI streams have an optional end-to-end deadline controlled by
  `AI_STREAM_TIMEOUT_SECONDS` (default `0`, meaning no cutoff). Internal
  exception text is logged, not returned to the client.

### Vercel entry point

`api/index.py` serves a single-password login page and issues a signed cookie.
Several properties matter here:

- The session cookie is `HttpOnly; Secure; SameSite=Lax` and is derived from an
  HMAC over the access password, so rotating the password invalidates every
  issued cookie.
- `DASHBOARD_AUTH_SECRET` supplies the signing key when set; otherwise the key is
  derived from the password. Nothing is hard-coded, so a leaked repository does
  not yield a forgeable cookie.
- When `DASHBOARD_AUTH_PASSWORD` is unset, authentication fails closed with HTTP
  503 instead of accepting an empty submission.
- The Bearer path accepts only the derived token — the raw password is not a
  valid token.
- Login request bodies obey `MAX_REQUEST_BODY_BYTES` and reject malformed
  `Content-Length` values.

Cookie authentication does not replace TLS. A public deployment should terminate
HTTPS at the platform or reverse proxy.

### WeChat Cloud Hosting entry point

`cloudrun_server.py` trusts identity headers injected by the WeChat gateway and
applies two gates:

- `WX_APPID` must match the gateway-reported app id, and an OpenID must be
  present. A request without `X-WX-SOURCE` is rejected with HTTP 401.
- Access requires either membership in `WX_ADMIN_OPENIDS` or a bearer token
  derived from `DASHBOARD_AUTH_PASSWORD`.

An unset password disables the password channel entirely rather than matching an
empty string. `/api/whoami` is reachable before the allowlist check on purpose —
a user needs their own OpenID in order to request access. `/healthz` is public.

Identity headers are only trustworthy because the gateway sets them. If this
handler is exposed without that gateway, any client can forge them; do not bind
it directly to the public internet.

## Agent and prompt boundary

- Dashboard context, recent chat history, and tool results are sent to the
  configured model provider. Do not use a provider or endpoint you do not trust.
- User text can influence tool selection. A prompt-injection attempt could ask
  the agent to request other months, force a refresh, or archive a month.
- `refresh=True` is still subject to the POS refresh floor and quota guard, but
  every dashboard or AI user shares the same provider credential and budget.
- The server has no user-level rate limiting. Add a gateway or application-level
  limiter before exposing it to unrelated users.
- The agent can return Markdown, ECharts JSON, and structured artifacts. The
  frontend parses JSON and renders through controlled components; it does not
  evaluate model output as JavaScript.

## Error handling

- Missing model key: HTTP 503 before streaming.
- Invalid input: HTTP 400 or 413.
- Provider failure or timeout: a generic SSE error event followed by `[DONE]`.
- POS download failure: serve a stale cached month when available; otherwise
  fail the request.
- Dashboard aggregation failure: HTTP 500 with an error payload. The local
  server logs the traceback.

## Not provided

AI-BI does not provide:

- multi-user authorization or tenant isolation;
- secret management or key rotation;
- audit logging;
- TLS termination;
- centralized metrics or tracing;
- a hardened sandbox, because no generated code is executed;
- regulatory compliance controls.

## Appropriate portfolio claims

The repository demonstrates:

- a privacy transformation at the data boundary;
- deterministic tools instead of generated-code execution;
- bounded request bodies and caches;
- path-containment checks for static files;
- Basic authentication at the Vercel entry point;
- explicit timeout and error behavior for SSE;
- tests for privacy, caching, HTTP input boundaries, SSE, and path traversal.

It does not claim production-grade authentication, compliance, or
infrastructure hardening.
