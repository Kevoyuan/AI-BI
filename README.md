# AI-BI

> Conversational retail BI powered by LangGraph, deterministic analytics, and resilient POS data access.

[English](README.md) · [简体中文](README_zh.md)

**AI-BI** is a conversational analytics system for retail operations: a business
dashboard paired with a **LangGraph ReAct agent** that reads the current
business context, calls deterministic analytical tools when it needs more data,
and returns natural-language explanations alongside structured visual artifacts.

The design principle is one sentence: **let the LLM decide *what to inspect*;
keep every business calculation in explicit, testable Python.** The model
chooses among parameterized tools and never executes generated code.

> Derived from a privately deployed system for real store operations, then
> sanitized for public inspection. Every brand identifier, coordinate, AppID,
> service name, and credential is a placeholder, and the bundled datasets are
> synthetic-label snapshots. See [Project origin and scope](#project-origin-and-scope).

## Three constraints that shaped the architecture

Most of the unusual shape of this codebase comes from three external
constraints, not from preference. Full reasoning in
[`docs/decisions.md`](docs/decisions.md).

<p align="center">
  <img src="docs/images/constraint_decisions.svg" alt="How three external constraints shaped the architecture: a 15-second gateway ceiling, no SSE to the mini program, and an agent that can loop or hang" width="100%" />
</p>

**1. A 15-second gateway ceiling.** WeChat's `callContainer` gateway aborts
requests at ~15s with error `102002`. A cold dashboard call has to log in to the
POS system, download six reports, parse Excel, and hit the weather API — far
beyond that budget. So the cache never blocks: it serves `ready` or `stale`
immediately and refreshes in a background thread, returns HTTP `202` when
nothing is cached yet, and prewarms hot queries at startup.
→ [ADR-2](docs/decisions.md#adr-2-serve-stale-data-immediately-refresh-in-the-background)

**2. No streaming to the mini program.** The same gateway cannot consume an SSE
stream, and a full model answer routinely exceeds 15s. So the browser gets SSE,
while the mini program gets `202 + jobId` plus polling, backed by a job registry
that can optionally share state across replicas through an atomic file store.
→ [ADR-3](docs/decisions.md#adr-3-async-job-polling-for-streaming-hostile-clients)

**3. A model that can loop or hang.** A single POS month download is eleven
HTTP calls with no aggregate bound. So the agent runs under three independent
limits — per-tool deadline, concurrency slots, and an explicit graph step cap —
and every failure returns structured data the model can explain, rather than an
exception that aborts the answer.
→ [ADR-4](docs/decisions.md#adr-4-tool-failures-are-data-not-exceptions)

## What the project demonstrates

- **Agentic AI orchestration** with LangGraph `StateGraph`, `ToolNode`, `tools_condition`, and optional server-side checkpointing.
- **Tool-grounded analytics** instead of free-form LLM-generated calculations.
- **Retail-specific analysis** for forecasting, weather impact, basket analysis, hourly sales patterns, product ABC analysis, recharge health, and product-level sales lookup.
- **Streaming AI UX** through Server-Sent Events (SSE), so responses can be rendered incrementally in the browser.
- **Async fallback for streaming-hostile clients**: `202 + jobId + polling` backed by a background job queue, with an optional shared job directory so any replica can answer the poll.
- **Bounded agent runtime**: per-tool deadline, tool concurrency slots, and an explicit graph step cap, so a slow data source or a looping model degrades into a readable message instead of a hung request.
- **Structured AI outputs** including ECharts charts, KPI cards, comparison cards, checklists, alerts, and tables.
- **Low-latency cache scheduling**: startup prewarm, `allow_stale` immediate returns, bounded entry count, and in-process concurrency guards.
- **Three deployment shapes**: local process, Vercel serverless function, and WeChat Cloud Hosting container with gateway identity checks. The Vercel entry serves authentication and `/api/dashboard` only — the AI routes need SSE and a persistent job registry, so they are not wired there.
- **Automated tests** covering the agent tool loop, analytical tools, cache behavior, HTTP/SSE boundaries, cloud hosting auth, Vercel login flow, and frontend rendering.
- **Production-derived architecture** adapted from an operational retail workflow into a reproducible public showcase.

---

## System overview

<p align="center">
  <img src="docs/images/system_architecture.svg" alt="AI-BI system architecture" width="100%" />
</p>

```text
Browser Dashboard                    WeChat mini program (contract layer)
  ├── GET  /api/dashboard            ├── POST /api/ai/chat-json → 202 jobId
  └── POST /api/ai/chat (SSE)        └── GET  /api/ai/result?jobId=
         │                                        │
         └───────────────┬────────────────────────┘
                         ▼
        CloudRun entry (gateway identity + allowlist)
         ├── GET  /healthz
         ├── GET  /api/warmup
         └── GET  /api/ai/cost-config
                         │
                         ▼
        Python HTTP Server
         ├── dashboard aggregation
         ├── cache scheduling (prewarm / stale / 202 building)
         ├── background AI job queue
         └── LangGraph ReAct agent
                  │
                  ├── current dashboard context
                  ├── fetch_pospal_data(...)
                  ├── run_analysis(...)
                  └── query_product_sales(...)
                          │
                          ▼
                 forecast / weather / basket
                 hourly / abc / recharge
                         │
                         ▼
        Resilient Data Layer
         ├── in-memory cache
         ├── Parquet cache
         └── bundled prewarmed sanitized data
```

- **Dashboard:** browser → dashboard API → cached/live POS data.
- **AI:** browser → SSE endpoint → LangGraph → deterministic tools → streamed text and visual artifacts.

| Layer | Main files | Responsibility |
|---|---|---|
| Web UI | `web_dashboard/` | Dashboard, AI drawer, artifact rendering, ECharts visualizations |
| Mini program contract | `miniprogram/utils/`, `miniprogram/pages/ai/ai.js` | Request wrapper, 202 polling, AI output rendering (no WXML/WXSS) |
| HTTP/SSE server | `web_dashboard_server.py` | Static files, six API routes, SSE streaming, body and cache limits |
| Cloud hosting entry | `cloudrun_server.py` | WeChat gateway identity, OpenID allowlist, shared-password unlock |
| Vercel entry | `api/index.py` | Single-password login page, cookie signing, serverless adapter |
| Cache scheduling | `modules/dashboard_cache.py` | Startup prewarm, TTL checks, `allow_stale` fallback, entry eviction |
| Background jobs | `modules/ai_jobs.py` | Async AI job snapshots and expiry |
| Agent orchestration | `modules/ai_assistant.py` | LangGraph state, ReAct loop, tool calling, streamed answers, usage pricing |
| Analytical tools | `modules/analysis_tools.py` | Parameterized retail-analysis entry points and product lookup |
| BI aggregation | `modules/dashboard_api.py` | Dashboard metrics and business-data aggregation |
| Data access | `modules/pospal_live_data.py`, `modules/pospal_*.py` | POS access, three-tier cache, quota protection, store timezone |
| Privacy | `modules/privacy.py` | Replaces member, order, and payment identifiers |
| Weather | `modules/weather_api.py` | Open-Meteo integration |
| Tests | `tests/` | Python agent/backend tests and Node.js frontend regression tests |

| Capability | Example |
|---|---|
| Sales forecast | Tomorrow / next-week estimates from historical sales |
| Weather impact | Compare weather conditions with sales performance |
| Basket analysis | Find products frequently purchased together |
| Hourly patterns | Revenue, traffic, and average-ticket peaks by hour |
| Product ABC | Identify core products and slow movers |
| Recharge health | Analyze stored-value usage and recharge inflow |
| Product drill-down | Query a specific product, merge same-barcode aliases, inspect trend and loss |

The agent can also return structured UI artifacts such as ECharts specs, KPI cards, comparison cards, checklists, callouts, and Markdown tables.

## Key modules

```text
web_dashboard/                 Browser dashboard + artifact renderer
web_dashboard_server.py        HTTP API + SSE streaming
modules/ai_assistant.py        LangGraph agent + tool routing
modules/analysis_tools.py      Deterministic retail analysis tools
modules/dashboard_api.py       BI aggregation
modules/pospal_live_data.py    POS access + cache/fallback chain
modules/weather_api.py         Weather integration
skills/                        Domain analysis logic
tests/                         Python + frontend regression tests
```

The agent receives a compressed snapshot of the dashboard as context. It can answer directly when the required information is already present, or call tools when the user asks for a different time range or a deeper analysis.

### State and memory

The browser owns conversation history by default. It stores sessions locally and sends the most recent ten messages with each request; the server validates and truncates them again. A process-local `MemorySaver` is available only to callers that provide a `thread_id` and omit history, so the normal Web UI does not use it.

Browser-owned history still supports multi-turn questions such as:

```text
"Which products were weak last month?"
"What about weekends only?"
"Based on that, what should I remove from the menu?"
```

The conversation state is kept separately from business-data retrieval logic, which makes the tool layer easier to test and reason about.

### Why tools instead of generated Python?

AI-BI lets the model choose from explicit, parameterized tools while business calculations remain deterministic Python functions.

This gives three practical advantages:

1. **Reproducibility** — the same tool parameters follow the same calculation path.
2. **Safer execution** — the model does not execute arbitrary generated Python.
3. **Testability** — business calculations can be unit-tested independently of the LLM.

---

## Six retail analysis capabilities

| Capability | Example tool call | What it returns |
|---|---|---|
| **Sales Forecast** | `run_analysis(analysis="forecast", horizon="tomorrow")` | Short-horizon sales estimate and confidence range based on recent history |
| **Weather Impact** | `run_analysis(analysis="weather")` | Historical sales sensitivity to weather plus weather-related operating signals |
| **Basket Analysis** | `run_analysis(analysis="basket", target_product="...")` | Co-purchase patterns, attachment rate, multi-item share, and Lift |
| **Hourly Sales Patterns** | `run_analysis(analysis="hourly")` | Hourly revenue, order count, average ticket, and daypart peaks |
| **Product ABC** | `run_analysis(analysis="abc")` | Revenue-based A/B/C segmentation and slow-moving product candidates |
| **Recharge Health** | `run_analysis(analysis="recharge")` | Recharge inflow, stored-value usage, and cash-flow-related indicators |

These tools are intentionally narrower than a generic code interpreter. The goal is to expose calculations that can be reviewed, tested, and reused across conversations.

---

## Structured AI outputs

The assistant can return more than plain text. The frontend parses structured fenced blocks and renders them as native UI components.

Supported artifact types include:

```text
chart       → ECharts visualization
metrics     → KPI cards
compare     → before/after or option comparison
checklist   → actionable task list
callout     → warning / recommendation block
Markdown    → tables and supporting explanation
```

Example:

````markdown
```metrics
[
  {"label":"Weekly Net Sales","value":"¥32.5K","change":"+14.2%","trend":"up"},
  {"label":"Loss Ratio","value":"2.1%","change":"-0.8%","trend":"down"}
]
```
````

---

## Streaming responses with SSE

`POST /api/ai/chat` responds as `text/event-stream`. LangGraph runs with `stream_mode="messages"`, and `AIMessageChunk` tokens are forwarded to the browser as they are produced.

```text
User question
   │
   ▼
LangGraph agent
   │
   ├── optional tool calls
   │
   ▼
AIMessageChunk stream
   │
   ▼
SSE endpoint
   │
   ▼
Browser renders the answer incrementally
```

SSE is used because the communication during generation is primarily server-to-browser and does not require a bidirectional WebSocket connection.

---

## Data resilience and demo mode

The public version can operate without live POS credentials by moving through a fallback chain:

```text
L1  In-memory runtime cache
 ↓
L2  Local Parquet cache
 ↓
L3  Bundled prewarmed sanitized datasets
```

The live-data path is retained from the operational architecture and includes configurable cache TTLs and quota protection so repeated dashboard requests do not unnecessarily hit the external POS source. Months absent from all three layers require POS credentials; there is no synthetic runtime fallback.

`python3 data/mock/generate_mock_data.py` can create standalone SQLite demo files for offline exploration, but the dashboard and agent do not read them as a fallback.

Open-Meteo is used for weather data and does not require an API key.

---

## Quick start

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI

python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

For AI chat, configure at least:

```env
DEEPSEEK_API_KEY=your_api_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
```

Run:

```bash
python3 web_dashboard_server.py --host 127.0.0.1 --port 8600
```

Open `http://127.0.0.1:8600`.

Live POS credentials are optional for the public demo; the data layer can fall back to sanitized prewarmed data and synthetic SQLite datasets.

A convenience launcher is also included for Unix-like environments:

```bash
bash start_dashboard.sh
```

### Optional: regenerate synthetic demo data

```bash
python3 data/mock/generate_mock_data.py
```

---

## Testing

Python tests cover the LangGraph assistant, its real tool-call loop, two-turn checkpoint behavior, analysis tools, dashboard API, cache behavior, POS adapters, weather logic, HTTP input limits, SSE lifecycle, and static-path containment. They use a dummy model key and never call a live LLM.

```bash
pytest -v
```

Frontend regression tests use Node's built-in test runner:

```bash
node --test tests/*.test.mjs
```

## Public showcase scope

This repository is derived from a privately deployed retail system. Credentials, customer-identifying information, store-specific configuration, and private operational data have been removed or replaced.

## Repository structure

```text
AI-BI/
├── api/
│   └── index.py                  # Authenticated Vercel-compatible entry point
├── data/
│   └── mock/                     # Synthetic demo-data generator
├── database/                     # Local SQLite demo data
├── docs/
│   └── images/                   # Architecture and product diagrams
├── modules/
│   ├── ai_assistant.py           # LangGraph ReAct agent and streamed responses
│   ├── analysis_tools.py         # Parameterized analytical tools
│   ├── dashboard_api.py          # BI aggregation layer
│   ├── pospal_live_data.py       # Live/cache/fallback data access
│   ├── pospal_openapi.py         # POS OpenAPI integration
│   ├── pospal_webapi.py          # POS Web integration
│   ├── pospal_quota.py           # Quota protection
│   ├── database.py               # SQLite helpers
│   └── weather_api.py            # Open-Meteo integration
├── prewarmed_cache/              # Sanitized offline datasets
├── skills/                       # Domain-analysis scripts and reference logic
├── tests/                        # Python + Node.js tests
├── web_dashboard/                # HTML/CSS/JS dashboard and artifact renderer
├── web_dashboard_server.py       # HTTP API and SSE server
├── start_dashboard.sh            # Convenience launcher
├── requirements.txt
└── .env.example
```

---

## Project origin and scope

This repository is derived from a privately deployed operational system. What is
reproduced here is that system's **current backend and deployment architecture**,
not an early slice: three agent tools, six API routes, cache scheduling with
startup prewarm, a background AI job queue, and three deployment shapes (local
process, Vercel function, WeChat Cloud Hosting container). It runs without live
POS credentials for the bundled sanitized months; months outside those still
need POS access. The AI assistant needs an OpenAI-compatible model API key —
DeepSeek is configured by default.

### What changed in the public version?

- Removed real credentials, customer-identifying information, and store-specific private data.
- Replaced private operational datasets with sanitized prewarmed Parquet data.
- Added a standalone synthetic SQLite generator for offline data-shape experiments; it is not a runtime fallback.
- Generalized or placeholdered store location (including weather coordinates), finance parameters, the mini program AppID, the cloud hosting service name, and the access password.
- Preserved the dashboard, LangGraph orchestration, analytical tools, cache scheduling, POS integration, cloud hosting authentication, and background job architecture.
- Added public-facing documentation, reproducible setup instructions, and deterministic test coverage.

### The mini program is kept as a contract layer only

`miniprogram/` holds the data and rendering logic extracted from the private mini program (~1400 lines), not a runnable mini program. The WXML layouts and WXSS styles (3482 lines, 43% of the client code) and the vendored `ec-canvas` adapter are intentionally excluded. The rationale is documented in [`miniprogram/README.md`](miniprogram/README.md).

What remains is precisely the part that explains why the backend looks the way it does: the gateway constraints described above, plus identity arriving as gateway-injected headers — which produced the OpenID allowlist.

### Known legacy scripts (not on any runtime path)

The following files were carried over as offline reference material during the extraction. None of them is imported by `web_dashboard_server.py`, `modules/analysis_tools.py`, or the test suite, so they do not affect installation or startup:

| File | Why it cannot be imported standalone |
| --- | --- |
| `skills/profit_cost/scripts/profit.py`, `roi.py` | Depends on `modules/config.py` (`CATEGORY_COST_RATIOS`), which is not part of this snapshot |
| `skills/daily_report/scripts/daily_summary.py` | Same as above |
| `skills/visualization/scripts/*.py` (5 files) | Depends on `plotly`, which is not listed in `requirements.txt`; kept as offline charting references |

To run them standalone you would need to supply a category cost-ratio mapping and install `plotly`. At runtime, cost ratios come from `modules/financial.py` and the dashboard finance panel configuration instead.

---

## Public showcase scope and limitations

AI-BI is the **public, sanitized representation of a privately deployed operational system**. The repository demonstrates the real architecture and workflow patterns, but its datasets, configuration, and runtime environment have been adapted for safe public inspection and reproducibility.

Current boundaries of the public version:

- The agent selects from a constrained set of domain tools rather than creating arbitrary analyses at runtime.
- The Web UI persists conversation history in the browser. The optional in-process `MemorySaver` is for server-owned threads and is not distributed persistence.
- The local server uses Python's `ThreadingHTTPServer`; it is intentionally lightweight rather than a full production web framework.
- Prewarmed datasets reproduce the data shape and workflow without exposing the private operational dataset; the synthetic SQLite generator is a separate offline utility.
- Organization-wide authorization, distributed state, centralized observability, and horizontal scaling are outside the scope of this public showcase.

The public repository therefore focuses on the parts that are useful to inspect directly: **agent orchestration, grounded analytics, retail data workflows, reliability mechanisms, caching/fallback design, and an end-to-end user-facing AI experience**.
