# Architecture

AI-BI is a browser dashboard served by a lightweight Python HTTP server, with a
LangGraph agent on the same origin. It is not a Streamlit application and does
not require a microservice architecture.

## System context

```text
Browser
  ├── GET /api/dashboard
  └── POST /api/ai/chat (SSE)
             │
             ▼
web_dashboard_server.py
  ├── static files
  ├── dashboard payload cache
  ├── query validation
  └── SSE response
       │                 │
       ▼                 ▼
modules/dashboard_api   modules/ai_assistant
       │                 │
       ▼                 ▼
modules/pospal_live_data  LangGraph answer/tools loop
       │                 │
       ├── memory cache   ├── fetch_pospal_data
       ├── Parquet cache  └── run_analysis
       └── POS download         │
                                ▼
                         modules/analysis_tools
                                │
                                ▼
                         skills/*/scripts
```

Weather data comes from Open-Meteo through `modules/weather_api.py`. The main
dashboard does not read sales data from monthly SQLite files.

## Repository boundaries

| Area | Responsibility |
|---|---|
| `web_dashboard/` | HTML/CSS/JS dashboard, AI drawer, SSE client, Markdown and ECharts artifact rendering |
| `miniprogram/utils/`, `miniprogram/pages/ai/ai.js` | Mini program contract layer: request wrapper, 202 polling, AI artifact rendering. Layouts and styles are intentionally excluded — see `miniprogram/README.md` |
| `web_dashboard_server.py` | Static files, six API routes, `/api/ai/chat` SSE, input limits, SSE lifecycle |
| `cloudrun_server.py` | WeChat Cloud Hosting entry: gateway identity, OpenID allowlist, shared-password unlock |
| `api/index.py` | Vercel entry point with a single-password login page and signed cookie |
| `modules/dashboard_cache.py` | Startup prewarm, TTL checks, `allow_stale` fallback, bounded entry table |
| `modules/ai_jobs.py` | Background AI job snapshots, polling support, expiry |
| `modules/ai_assistant.py` | LangGraph state, prompt assembly, three tool definitions, streaming, usage pricing |
| `modules/analysis_tools.py` | Parameterized entry points for six analyses plus product-level lookup |
| `modules/dashboard_api.py` | Date filtering, KPI and business-data aggregation, finance parameter resolution |
| `modules/pospal_live_data.py` | Monthly cache, Parquet persistence, POS download, stale-cache fallback, store timezone |
| `modules/pospal_webapi.py`, `modules/pospal_openapi.py`, `modules/pospal_quota.py` | POS export/API adapters and request-budget protection |
| `modules/privacy.py` | Replaces member, staff, store, transaction, and payment identifiers |
| `modules/database.py`, `modules/financial.py` | Local financial parameters and SQLite helpers |
| `skills/deep_analysis/scripts/`, `skills/forecast_alert/scripts/`, `skills/profit_cost/scripts/recharge_health.py` | Pure-pandas analysis functions actually imported by `modules/analysis_tools.py` |
| `data_scrapy.py` | Standalone POS report ingestion utility |
| `Dockerfile`, `.dockerignore`, `wxcloud.config.json` | Container build for WeChat Cloud Hosting |
| `tests/` | Python agent/backend tests and Node.js frontend regression tests |

Only the script files listed above are reachable from the running application.
Other files under `skills/` are offline reference material carried over from the
private repository and are not imported at runtime; see the README section
"Known legacy scripts" for details.

## Dashboard request path

1. `web_dashboard/app.js` requests `/api/dashboard` with a preset, month, or
   explicit date range.
2. `DashboardHandler` validates the query and rejects incomplete or reversed
   date ranges.
3. `_get_cached_payload()` returns a bounded in-process payload when it is still
   inside the 900-second TTL.
4. On a miss, `get_dashboard_payload()` calls `fetch_live_pospal_data()` for
   every covered month.
5. `fetch_live_pospal_data()` checks memory and Parquet caches, then downloads
   and parses POS exports only when needed.
6. Frames pass through `sanitize_live_data()`, are aggregated by
   `dashboard_api.py`, and are returned as JSON.

## AI request path

1. The browser posts a question, current range, and recent history to
   `/api/ai/chat`.
2. The server rebuilds the dashboard context from its payload cache, falling
   back to the posted payload or the current month.
3. `stream_answer()` builds LangGraph messages and runs the compiled graph.
4. The model either answers directly or emits tool calls.
5. `ToolNode` executes one of the three deterministic tools:
   `fetch_pospal_data`, `run_analysis`, or `query_product_sales`.
6. The answer node receives the tool result and streams the final explanation.
7. The server forwards `token`, `status`, and `usage` events as SSE, then sends
   `[DONE]`.

## Memory model

The browser owns conversation history for the normal UI. It persists sessions in
`localStorage` and sends the most recent ten messages. `_normalize_history()` in
`web_dashboard_server.py` re-validates every turn before the model sees it:
unknown roles, non-string or empty content, and non-list containers are dropped
rather than coerced, the last 10 turns are kept, and each message is capped at
6000 characters.

A process-local `MemorySaver` exists for server-owned callers that pass a
`thread_id` and omit history. It is not used by the web UI and is not durable or
shared across processes.

## Deployment modes

### Local

`web_dashboard_server.py` runs with `ThreadingHTTPServer` and defaults to
`127.0.0.1`. It has no end-user authentication; use it on a trusted machine.

### Vercel

`api/index.py` subclasses the same handler. Every GET and POST requires HTTP
Basic credentials from `DASHBOARD_AUTH_USER` and `DASHBOARD_AUTH_PASSWORD`.
Missing configuration returns HTTP 503. The deployment uses `/tmp` for the POS
cache and environment variables for financial parameters.

This entry exposes authentication and `/api/dashboard` only. The AI routes are
not wired here: serverless function duration and the missing persistent job
registry make SSE and 202 polling unsuitable, so the dashboard loads but the AI
drawer is unavailable on this deployment.

### WeChat Cloud Run

`cloudrun_server.py` subclasses the same handler and adds an identity gate
before any business route. WeChat Cloud Hosting injects `X-WX-SOURCE`,
`X-WX-APPID`, and `X-WX-OPENID`; the handler rejects requests without them,
rejects a mismatched `WX_APPID`, then requires either an OpenID in
`WX_ADMIN_OPENIDS` or a per-user token derived with HMAC from
`DASHBOARD_AUTH_PASSWORD`. An unset password disables the token channel instead
of matching an empty string.

The container binds `0.0.0.0:80`, prewarms the current month / today / week
payloads at startup, and serves both AI routes: `/api/ai/chat` for SSE clients
and `/api/ai/chat-json` for the mini program, which cannot consume a stream and
is cut off by the gateway after roughly 15 seconds.

## Design decisions

- **Deterministic analytics:** the model selects tools, but calculations remain
  reviewable Python functions. No generated code is executed.
- **Shared data path:** the dashboard and agent use the same aggregation and POS
  cache rather than separate data loaders.
- **Privacy boundary:** identifiers are replaced before caching or returning
  data. Product names and business measures remain intact.
- **Bounded resources:** request bodies, payload cache entries, and AI stream
  duration have configurable limits.
- **Graceful POS degradation:** a failed refresh can serve a stale cached month;
  without cache, the request fails rather than inventing data.

## Current constraints

- `ThreadingHTTPServer` is intentionally lightweight, not a full production web
  framework.
- Payload and monthly caches are process-local. Vercel instances do not share
  memory.
- SQLite is used for local financial parameters and standalone demo generation,
  not as the live sales-data source.
- Tool execution is bounded by `AI_TOOL_TIMEOUT_SECONDS` and
  `AI_MAX_CONCURRENT_TOOLS`, and the graph by `AI_MAX_GRAPH_STEPS`. A timed-out
  tool still finishes inside its worker thread — Python cannot kill a running
  thread — so the deadline protects the request, not the process. The slot limit
  is what bounds how many such threads can exist at once.
- The AI job registry is in module memory unless `AI_JOB_STORE_DIR` points at a
  directory shared by all replicas. With the file store, records are atomic per
  file but not transactional: two processes writing the same job id would be
  last-write-wins, which job id uniqueness prevents in practice.
- Organization-wide authorization, distributed state, centralized
  observability, and horizontal scaling are outside this repository's scope.
