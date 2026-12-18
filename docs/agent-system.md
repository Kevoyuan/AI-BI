# Agent System

The AI assistant is a LangGraph tool-calling loop backed by an OpenAI-compatible
chat model. It does not route requests through a separate classifier, generate
Python, or execute generated code.

## Graph

The graph is defined in `modules/ai_assistant.py`:

```text
START
  -> answer
       -> no tool calls -> END
       -> tool calls    -> tools
                             -> answer
```

```python
g = StateGraph(AIState)
g.add_node("answer", _answer_node)
g.add_node("tools", ToolNode(TOOLS))
g.add_edge(START, "answer")
g.add_conditional_edges("answer", tools_condition)
g.add_edge("tools", "answer")
```

`answer` builds a system prompt from the compressed dashboard context, binds
the tool schemas to the model, and appends the current message history.
`ToolNode` executes the selected tool and returns a `ToolMessage`; the same
`answer` node then explains the result. There is no separate summarizer agent.

## State

`AIState` contains:

| Field | Purpose |
|---|---|
| `messages` | LangGraph message list with the `add_messages` reducer |
| `context` | Compressed dashboard snapshot for the system prompt |
| `question` | Initial user question; retained for traceability |

The normal web client owns conversation history. It sends up to ten recent
messages with each request. `_normalize_history()` in `web_dashboard_server.py`
drops turns with an unknown role, non-string content, or empty text, keeps the
last ten, truncates each message to 6000 characters, and only then passes the
result to `stream_answer()`. `stream_answer()` applies the same ten-message
window again so direct callers get the same bound.

`MemorySaver` is available only when a caller supplies `thread_id` and omits
history. This prevents the same messages from being stored twice. The browser
UI uses client history, so it does not activate the checkpointer.

## Tools

`TOOLS` contains three deterministic tools:

### `fetch_pospal_data`

Fetches dashboard data for a preset, month, single date, or date range. It
supports `digest`, `chart`, `summary`, `full`, and `raw` scopes, optional
refresh, and optional month archiving. It delegates to
`modules.dashboard_api.get_dashboard_payload()` and therefore shares the same
cache and POS data path as the dashboard.

It always calls the payload builder with `allow_stale=not refresh`, so an expired
local copy is returned immediately instead of holding the request open for a
PosPal login plus eleven report downloads — that path exceeds WeChat's ~15 s
`callContainer` budget.

### `run_analysis`

Dispatches one of six preset analyses:

| Analysis | Implementation |
|---|---|
| `forecast` | `skills/forecast_alert/scripts/prediction.py` |
| `weather` | `weather_impact_summary()` and weather alerts |
| `basket` | `analyze_basket_cross_sell()` |
| `hourly` | `analyze_hourly_traffic()` |
| `abc` | `analyze_product_abc()` |
| `recharge` | `analyze_recharge_health()` |

### `query_product_sales`

Looks up a single product's sales rows, rename history, volume trend, and loss
records. Accepts a name or barcode and an optional date window. It exists because
the six preset analyses aggregate by category; "how did this one product do" is
a different query shape that would otherwise force the model to request `raw`
rows and aggregate them in prose.

The model chooses the tool and arguments. Business calculations remain in
explicit Python functions, so they can be tested without a model call.

## Bounded execution

`ToolNode` receives `GRAPH_TOOLS`, not the raw tools. Each entry is a
`StructuredTool` built by `_bounded()` that keeps the same name, description, and
JSON schema but adds two limits:

- **deadline** — `AI_TOOL_TIMEOUT_SECONDS` (default 90) wraps the async call in
  `asyncio.wait_for`. Without it a tool could hold the graph open forever, since
  `DEEPSEEK_TIMEOUT_SECONDS` only bounds the model call and has already elapsed.
- **concurrency** — `AI_MAX_CONCURRENT_TOOLS` (default 4) slots, acquired inside
  the worker thread. `wait_for` cannot kill a thread that is already running the
  body, so the slot limit is what prevents a slow month download from spawning an
  unbounded pile of threads. A call that cannot get a slot within 5 seconds is
  rejected instead of queuing behind it.

A deadline, a full slot table, or any exception inside the tool is **returned as
data** — `{"tool": ..., "ok": false, "error": ...}` — rather than raised.
`ToolNode` does not convert an arbitrary exception into a `ToolMessage`; it
propagates and aborts the whole answer. Returning the failure keeps the model in
the loop so it can tell the user what to retry.

The synchronous body stays available for `.invoke()`, which is why the unit tests
and any non-LangGraph caller can call the tools directly without a deadline.

## Step cap

`AI_MAX_GRAPH_STEPS` (default 12) is passed as `recursion_limit` on every run. One
`answer -> tools -> answer` cycle costs two steps, so 12 allows five tool rounds.
When the cap is reached the stream ends with an actionable message
("拆成更具体的小问题") rather than a stack trace; without an explicit limit
LangGraph would default to 25 and a looping model would spend 25 model calls
before stopping.

## Output budget

`AI_MAX_OUTPUT_TOKENS` (default 4096) sets `max_tokens`. The system prompt asks
for a complete diagnosis, and the earlier hardcoded 1500 truncated answers
mid-sentence. The value is part of the client cache key, so changing it takes
effect without a restart.

## Context assembly

The web client pins its displayed dashboard using `snapshotId` before
sending the first attempt and any network retry. A bounded, process-local
ledger retains only the inputs needed to build the assistant context, not raw
POS rows. The digest includes the core metric quality states and available
comparison dates and deltas. A missing/expired snapshot (including after a
restart or a different replica) returns HTTP 409 and asks the user to refresh;
an explicitly selected date never silently switches to the current month.
Old clients may still send an exact date/range but do not get version pinning.

For a server-confirmed bundled sample snapshot, both chat endpoints use the
pinned summary only. The graph refuses tool calls before execution and never
reads PosPal, weather or another time window for that turn. A question outside
the sample coverage should be answered as unavailable, not with a live fallback.
The browser resends the original snapshot on retry and sends prior sample
messages only for that same snapshot; prior live conversation is not supplied
as sample evidence. This does not turn the model into a deterministic answerer:
the route is enforced, while wording and factual accuracy still need evaluation.

The snapshot also retains up to 31 observed daily aggregates (date, validated
net receipts and order count only). A missing date is not zero, and a
single day excluded from an odd-length comparison does not imply inactivity.
Product rankings in the summary are based on receipts, not an all-product
ranking by units. The category margin row is a report-derived proxy, not a
cost-based financial margin or a basis for purchasing decisions.


`build_context_from_payload()` converts the dashboard JSON into a compact text
snapshot containing:

- range and data source;
- core KPIs;
- alerts;
- top products;
- category margin;
- weekday pattern;
- operating efficiency;
- slow-moving products.

`SYSTEM_TEMPLATE` adds operating guidance, tool-use rules, and the supported
artifact formats. `DOMAIN_KNOWLEDGE` contains thresholds and retail heuristics;
it is not a runtime skill registry.

## Streaming

`stream_answer()` runs the graph with `stream_mode="messages"` and yields:

- `{"status": "tool", ...}` when a tool call starts;
- `{"token": ...}` for answer text;
- `{"usage": ...}` with token counts and estimated cost when the provider
  returns usage metadata.

`web_dashboard_server.py` writes these events as SSE and terminates the response
with `[DONE]`. The server applies a configurable end-to-end timeout through
`AI_STREAM_TIMEOUT_SECONDS` and returns a generic error event rather than
exposing internal exception text.

## Error behavior

- Missing API key: HTTP 503 before the stream starts.
- Invalid or oversized JSON body: HTTP 400 or 413.
- Analysis exception: `run_analysis` returns an `error` field for the model to
  explain.
- A supplied date that cannot be parsed, or a range missing either endpoint,
  returns a tool error before a data lookup. It never silently selects the
  current month. An omitted date still uses the tool’s documented default.
  Exact start/end dates are preserved when the request also supplies matching
  year/month fields. Relative dates use the store’s clock (Asia/Shanghai);
  the explicit `month` preset means month-to-date, whereas `YYYY-MM`
  identifies the whole calendar month.
- Tool deadline exceeded, all slots busy, or a tool raising: the bounded wrapper
  returns `{"ok": false, "error": ...}` so the model can explain and suggest a
  retry, instead of the graph aborting into a generic server error.
- Step cap reached: `GraphRecursionError` is caught in `stream_answer()`, which
  emits an `{"error": ...}` event asking the user to split the question.
- Provider or stream failure: the server logs the exception and sends a generic
  SSE error event, followed by `[DONE]`.
- Timeout: the server stops the stream and sends an error event.
- Download failure with a cached month available: the data layer serves the
  stale cache. Without cached data, the request fails.
- Shared job directory unwritable: `ai_jobs` logs a warning and keeps writing to
  memory, so a broken volume degrades polling rather than the answer.

## Background jobs

`/api/ai/chat-json` collects the stream in a thread and returns `202` with a job
id; the client polls `/api/ai/result?jobId=...`. The registry stores records in
module memory by default. Set `AI_JOB_STORE_DIR` to a directory every replica can
see and records are additionally written with an atomic `os.replace`, so a poll
can be answered by any replica and a finished job survives a restart until
`AI_JOB_TTL_SECONDS` expires. `purge_store()` sweeps orphan records at startup.

## Testing

Tests replace `ChatOpenAI` with a deterministic fake. They cover:

- direct answer and streamed tokens;
- one real `answer -> tools -> answer` cycle, asserting the tool actually ran;
- two-turn `MemorySaver` behavior;
- tool argument parsing and dispatch;
- tool deadline expiry and slot exhaustion;
- the step cap producing an actionable error;
- SSE success, error, timeout, and HTTP input boundaries;
- static path traversal rejection;
- job records visible across a simulated second replica.

Tests do not measure live-model tool-selection accuracy. There is no labelled
router evaluation set because there is no router component.

## Components that are not present

This version does not contain `RouterAgent`, `SkillRegistry`,
`DataAnalysisAgent`, provider factories, generated-code execution, Plotly
rendering, Streamlit pages, or an `evals/` router suite. Documentation that
describes those components applies to an older architecture.
