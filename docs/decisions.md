# Architecture decisions

Each record states the constraint that forced the decision, the alternatives
that were rejected, what was chosen, and what the choice costs. The goal is to
make the reasoning inspectable, not to justify the code after the fact.

Status values: `accepted` (in force), `superseded` (replaced by a later record).

---

## ADR-1 — Never let the model compute business numbers

**Status:** accepted

### Constraint

A retail owner asks "which products should I drop from the menu?" The answer
depends on margin, basket attachment, and trend. An LLM is good at deciding
*what to look at* and bad at arithmetic over thousands of rows.

### Alternatives rejected

| Option | Why not |
|---|---|
| Let the model write Python/SQL and execute it | Arbitrary code execution from model output; results are not reproducible; cannot be unit-tested |
| Give the model the raw rows and ask for an answer | Token cost scales with data size; arithmetic is unreliable; no audit trail |
| Fixed prompt chain (no tools) | Cannot answer a question about a period the prompt did not include |

### Decision

The model chooses among explicit, parameterized tools. Every business
calculation lives in a plain Python function that can be called and tested
without an LLM.

Concretely: `run_analysis(analysis="basket", target_product="...")` dispatches
to one of six functions in `modules/analysis_tools.py`. There is no `exec()`,
`eval()`, dynamic import, or SQL string built from model output anywhere in the
repository — `docs/security.md` states this as a boundary.

### Cost

- The agent cannot answer a question outside the six analyses. A new analysis
  means writing and testing a new function.
- Tool schemas are a public contract: changing a parameter shape is a breaking
  change for prompts and tests.

### Why it was worth it

Reproducibility (same parameters → same path), safety (no arbitrary execution),
and testability (calculations unit-tested with no network and no model). The
second point is what makes the test suite runnable in CI with a dummy key.

---

## ADR-2 — Serve stale data immediately, refresh in the background

**Status:** accepted

### Constraint

WeChat's `wx.cloud.callContainer` gateway aborts a request after roughly 15
seconds with error `102002`. A cold `/api/dashboard` call has to log in to the
POS system, download six reports, parse Excel files, and call the weather API —
comfortably beyond that budget. The gateway timeout is not configurable from
the container.

### Alternatives rejected

| Option | Why not |
|---|---|
| Block the request until the build finishes | Guaranteed gateway timeout on any cold call |
| Return an error and let the client retry | User sees an error on first open; retries just re-trigger the same timeout |
| Cache everything for a long TTL with no background work | Data silently goes stale; no path to freshness |
| Precompute on a schedule only | First request after a restart still misses; arbitrary date ranges are not precomputable |

### Decision

A process-wide cache keyed by dashboard query with three observable states:

- `ready` — fresh entry, returned as-is.
- `stale` — expired copy returned **immediately**, refresh runs in a background
  thread. The user sees slightly old numbers instead of a timeout.
- `building` — nothing cached yet, so return HTTP `202` and let the client poll.

Startup prewarm builds the hot queries in a background thread, so by the time a
user opens the client the data is usually already there. A background build is
two-phase: build from the (possibly expired) disk cache first so provisional
numbers appear quickly, then perform the real download in the same thread.

Three limits keep this from degrading under load:

- `DASHBOARD_MIN_REBUILD_INTERVAL` (60s) — prevents refresh storms.
- `DASHBOARD_SYNC_BUILD_WAIT` (8s) — how long the *first* request may block
  before falling back to `202`. Kept well under the ~15s gateway ceiling.
- `POSPAL_DASHBOARD_CACHE_MAX_ENTRIES` (32) — keys include an arbitrary date
  range, so an unbounded table would let crafted requests grow process memory
  without limit. Eviction prefers entries with no payload, then oldest.

### Cost

- The UI must render a `stale` badge honestly rather than pretending the data
  is current.
- Background threads hold POS quota; the minimum rebuild interval is a
  deliberate trade of freshness for quota protection.
- Two-phase builds can briefly show provisional numbers that differ from the
  final ones.

---

## ADR-3 — Async job + polling for streaming-hostile clients

**Status:** accepted

### Constraint

Same 15-second gateway ceiling as ADR-2, plus: the gateway's private protocol
cannot consume a Server-Sent Events stream. A full model answer routinely takes
longer than 15 seconds. So the browser path (`POST /api/ai/chat`, SSE) is
unusable from the mini program.

### Alternatives rejected

| Option | Why not |
|---|---|
| Reuse the SSE endpoint from the mini program | The gateway protocol cannot consume SSE |
| Shorten answers to fit under 15s | Truncates analysis; the product requirement is a full diagnosis |
| WebSocket | The gateway does not expose an upgrade path to the container |
| Synchronous JSON with a longer client timeout | The gateway timeout is server-side; a client-side timeout change does not help |

### Decision

`POST /api/ai/chat-json` hands the work to a background thread and returns
`202` with a job id. The client polls `GET /api/ai/result?jobId=`.

The registry (`modules/ai_jobs.py`) has two storage modes:

- **memory** (default) — a module-level dict, matching the single-process
  `ThreadingHTTPServer` deployment.
- **shared file store** — set `AI_JOB_STORE_DIR` to a directory all replicas
  can see. Jobs are written with an atomic `os.replace`, so any process can
  answer a poll and a finished job survives a restart until its TTL expires.

### Why a file store and not Redis

The deployment already mounts a volume for the Parquet cache. Adding a broker
would make the reference architecture harder to run without making it better.
The file store is explicitly **not** transactional: two processes racing on the
same job id would be last-write-wins. Job ids are per-process unique
(`ai-{ms}-{uuid8}`), so in practice one writer owns each record.

### Cost

- The client needs polling logic and a retry policy — `miniprogram/utils/api.js`
  carries both, including retry on `102002` and network jitter.
- The memory mode returns `404` for a poll that lands on a different replica.
  This is documented rather than hidden.
- Polling wastes requests compared with a pushed stream.

---

## ADR-4 — Tool failures are data, not exceptions

**Status:** accepted

### Constraint

A single POS month download is eleven HTTP calls, each with its own socket
timeout (30–120s). Every individual request is bounded, but the aggregate is
not: one `refresh=True` can occupy a tool thread for several minutes. The model
call has already returned by the time the tool node runs, so
`DEEPSEEK_TIMEOUT_SECONDS` does not cover it.

Separately, a looping or confused model can call tools indefinitely.

### Alternatives rejected

| Option | Why not |
|---|---|
| Let exceptions propagate | `ToolNode` does not convert an arbitrary exception into a `ToolMessage` — it propagates, which aborts the whole answer and leaves the user with a generic "service unavailable" |
| Rely on the model's own timeout | Covers the model call only, not tool execution |
| Trust LangGraph's default recursion limit (25 steps) | 25 model calls before failing is expensive and slow, and the failure is not user-readable |

### Decision

Three independent bounds, each degrading into a readable message:

1. **Per-tool deadline** — `AI_TOOL_TIMEOUT_SECONDS` (90s) via
   `asyncio.wait_for(asyncio.to_thread(...))`.
2. **Concurrency slots** — `threading.BoundedSemaphore(AI_MAX_CONCURRENT_TOOLS=4)`,
   acquired *inside* the worker thread. A caller that cannot get a slot within
   5s is rejected rather than queued.
3. **Graph step cap** — `AI_MAX_GRAPH_STEPS=12` passed as `recursion_limit`,
   with `GraphRecursionError` caught and turned into an explanation.

Every failure — timeout, slot rejection, or an exception inside the tool —
returns `{"tool": ..., "ok": false, "error": ...}` so the model can explain what
happened and suggest a narrower question. `run_analysis` already used this
shape, so the rest of the module now matches it.

### Why a semaphore in the worker thread

`asyncio.wait_for` cannot kill a thread that is already inside the tool body.
The deadline stops the *graph* from waiting forever, but the thread keeps
running. The slot limit is what stops thread pile-up. A `BoundedSemaphore`
rather than `asyncio.Semaphore` because each request builds its own event loop —
a semaphore bound to a different loop has affinity problems.

### Cost

- A timed-out tool keeps consuming a slot until its thread actually returns.
  The bound is on concurrency, not on wall-clock cleanup.
- A rejected call is a failure the model must explain, which costs tokens and
  can read as unhelpful. Better than a hung request.

---

## ADR-5 — Three-tier data fallback, no synthetic runtime data

**Status:** accepted

### Constraint

The system must stay useful when the POS API is slow, rate-limited, or
unreachable — and the public version must run with no POS credentials at all.

### Alternatives rejected

| Option | Why not |
|---|---|
| Live calls only | Any POS outage takes the dashboard down |
| Generate synthetic data as a runtime fallback | Silently serving invented numbers as if they were real is worse than an error |
| Redis as a shared cache tier | Adds a dependency the reference architecture does not otherwise need |

### Decision

```
L1  in-memory runtime cache
 ↓
L2  local Parquet cache
 ↓
L3  bundled prewarmed sanitized datasets
```

Months absent from all three layers require POS credentials. There is no
synthetic runtime fallback — a separate offline generator
(`data/mock/generate_mock_data.py`) exists for data-shape experiments only, and
the dashboard never reads it.

Cache TTLs are asymmetric on purpose: the current month refreshes at most every
6 hours (protecting the free POS quota), while archived months are treated as
immutable for 30 days.

### Cost

- Three code paths to test and keep consistent; `tests/test_pospal_cache.py`
  covers the Parquet round-trip, legacy pickle migration, and archive pinning.
- A month that is neither cached nor bundled returns an error rather than
  numbers. This is the intended behaviour.

---

## ADR-6 — Identifier replacement at the data boundary

**Status:** accepted

### Constraint

Live POS data contains member names, phone numbers, order ids, payment
serial numbers, and staff identifiers. The public repository must be inspectable
without exposing any of it.

### Alternatives rejected

| Option | Why not |
|---|---|
| Ship no data at all | The dashboard and agent cannot be demonstrated or tested |
| Aggregate to daily totals only | Destroys the row-level detail that basket, hourly, and ABC analysis depend on |
| Anonymize at query time in the UI | Raw identifiers still reach the cache, the agent context, and the logs |

### Decision

`modules/privacy.py` replaces identifiers with stable synthetic labels
(`MEMBER-0155`, `PHONE-0001`, `STORE-0001`, `STAFF-0001`, `PAY-0001`,
`TXN-0001`) at three unavoidable points in `modules/pospal_live_data.py`: after
download, after loading the Parquet cache, and after loading a legacy pickle.
Product names and business measures are preserved so analysis stays meaningful.

Stable labels rather than random ones, because basket analysis needs to group
by the same member across rows.

### Cost and honest limit

This is **not** a complete anonymization program. It provides no k-anonymity, no
differential privacy, no retention enforcement, and no secret-scanning gate.
Timing and product-mix patterns remain. `docs/security.md` states this limit
explicitly, and any newly bundled dataset should be reviewed before publishing.

---

## ADR-7 — Lightweight HTTP server instead of a web framework

**Status:** accepted

### Constraint

The reference architecture should be runnable with `pip install -r
requirements.txt` and one command. It also has to stream SSE and run background
threads.

### Alternatives rejected

| Option | Why not |
|---|---|
| FastAPI / Starlette | Pulls in an ASGI server and a dependency tree the project does not otherwise need |
| Flask | SSE and long-lived background jobs are awkward without extra extensions |
| Split into microservices | No team, no independent scaling requirement; adds deployment surface for no gain |

### Decision

`ThreadingHTTPServer` from the standard library, with explicit handling for the
parts a framework would have provided:

- Static path containment via component-wise `Path.relative_to` (a traversal
  attempt is a `403`, not a file read).
- `MAX_REQUEST_BODY_BYTES` (512 KiB) with `400`/`413` responses.
- `AI_STREAM_TIMEOUT_SECONDS` for stream lifetime.
- SSE responses set `Connection: close` and `close_connection = True` so a
  client disconnect is not mistaken for a finished stream.

### Cost

- No middleware ecosystem, no request validation library, no async request
  handling. Each boundary is hand-written and hand-tested
  (`tests/test_ai_server.py`).
- Single process: horizontal scaling needs the shared job store from ADR-3.
- This is a deliberate ceiling. It is a reference architecture, not a hardened
  multi-tenant service — `docs/security.md` says so.

---

## ADR-8 — The Vercel entry serves no AI routes

**Status:** accepted

### Constraint

Three deployment shapes exist: local process, Vercel serverless function, and
WeChat Cloud Hosting container. The AI routes need SSE and a persistent job
registry. A serverless function is neither.

### Decision

`api/index.py` provides a single-password login page, signed cookie
authentication, and `/api/dashboard` — nothing else. The AI routes are not
wired there. The Cloud Hosting entry (`cloudrun_server.py`) is the deployment
that serves everything, because it is a long-lived container with gateway
identity headers.

### Cost

Two entry points to keep consistent, and a deployment where the AI assistant is
simply unavailable. Documented rather than papered over with a stub that would
fail at runtime.

---

## Reading order

For a quick pass over the reasoning: ADR-2 and ADR-3 are the two that the
external gateway constraint produced, and they explain most of the unusual
shape of this codebase. ADR-1 and ADR-4 are the agent-safety pair. ADR-5
through ADR-8 are data and deployment boundaries.
