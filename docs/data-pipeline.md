# Data Pipeline

The dashboard reads live or cached POS exports. It does not load sales data from
the monthly SQLite demo databases. SQLite is limited to local financial
parameters and standalone demo generation.

## Core metric contract

The dashboard publishes `kpis` and `metricQuality` together for net sales,
orders, signed item quantity, average order value, and recorded write-offs. A missing or unreadable
report, invalid input, or unverified absence yields `null`, not zero. A
well-formed, empty report can yield zero; a zero-count period has no average
order value. Older cached reports without quality evidence are not treated as
verified empty. Signed refunds are included in net sales; orders count
distinct source transaction IDs, including separately identified refunds.
The dashboard totals and assistant product lookup share the same reducers for
net sales, receipts and signed item quantity. Quantity keeps fractional units.
If a receipt ID is missing, the product tool reports orders as unavailable
instead of counting sales lines.

The offline HTTP contract test independently reads the versioned July Parquet
and checks the dashboard response and a real LangGraph SSE turn with a scripted
model. It tests evidence transport, not hosted model accuracy. To also
measure an actual provider response on **bundled public sample data only**,
configure `DEEPSEEK_API_KEY` and explicitly opt in (this makes a billed call):

```bash
AI_BI_LIVE_EVAL=1 python -m pytest -q tests/test_ai_server.py -k 'public_sample_metrics and live'
```


The privacy filter assigns order labels per monthly bundle. Multi-month
reads qualify those labels by bundle before aggregation and use the same
namespace for detail joins. That avoids collisions between anonymous labels;
it does not assert that production IDs are globally unique or infer a link
between different-month transactions.

`meta` contains source kind, per-bundle capture times, store timezone, and
currency. Capture timestamps describe the inputs since they were cached, not
a promise that the period is complete. A dashboard response also includes a
`snapshotId` for referring to exactly that rendered version in chat.

## Runtime dashboard path

```text
GET /api/dashboard
  -> DashboardHandler validates query
  -> _get_cached_payload() (900 s in-process cache)
  -> get_dashboard_payload(query)
  -> fetch_live_pospal_data(year, month)
       -> memory cache
       -> disk Parquet cache
       -> bundled prewarmed cache
       -> POS download when refresh is required
  -> sanitize_live_data()
  -> dashboard aggregation
  -> JSON response
```

### Cache lookup

`fetch_live_pospal_data()` checks, in order:

1. the in-process monthly cache;
2. `POSPAL_REPORT_CACHE_DIR`;
3. `prewarmed_cache/pospal-months/YYYY-MM`;
4. `.cache/pospal-months/YYYY-MM`.

A cache entry is reused when it is inside its TTL. Archived months do not expire
on normal reads.

### Store wall clock

`modules/pospal_live_data.py` exposes `store_now()` and `store_today()`, which
read the clock in `STORE_TIMEZONE` (default `Asia/Shanghai`). Cloud containers
run on UTC, so using the process clock would render "today" as yesterday until
08:00 Beijing time and "this month" as last month for the first eight hours of
the 1st. Every preset resolution, TTL decision, and closed-month check goes
through these helpers.

### `allow_stale` fast path

`fetch_live_pospal_data(..., allow_stale=True)` returns an expired cached copy
immediately instead of blocking on a PosPal login plus eleven report downloads.
Request handlers use it (the tool layer sets `allow_stale=not refresh`) so a
response fits inside WeChat's ~15 s `callContainer` budget; a background thread
refreshes the entry afterwards. When no copy exists at all the call still falls
through to a normal fetch, so cold starts produce data. `force_refresh=True`
ignores `allow_stale`.

Reads happen outside the download lock: lookups are read-only and a concurrent
downloader only improves the cache, so holding the lock would make every
`allow_stale` reader queue behind an in-flight refresh — exactly the latency the
flag exists to avoid.

The in-memory entry table is bounded by `POSPAL_DASHBOARD_CACHE_MAX_ENTRIES`
(default 32). Keys include an arbitrary date range, so the bound is what keeps a
crafted query stream from growing process memory without limit; eviction drops
entries that never produced a payload first, then the least recently built ones,
and never drops an entry with an in-flight build.

### POS download

When a refresh is required, `modules/pospal_live_data.py` calls
`data_scrapy.login_session()` and `download_reports_via_webapi()`, writes exports
to a temporary directory, and parses them with `load_report_directory()`.

The download is protected by:

- a process lock around monthly fetches;
- a current-month TTL of 6 hours;
- a closed-month TTL of 30 days;
- a minimum force-refresh interval of 6 hours;
- optional archive pinning;
- the POS quota guard.

If a refresh fails and a cached copy exists, the stale copy is returned. If no
copy exists, the request fails. There is no fabricated fallback.

### Privacy boundary

Parsed data is passed through `sanitize_live_data()` before it enters the cache
or response. Identifier columns are replaced with stable synthetic labels.
Product names and business measures remain available for analysis.

For anonymized monthly bundles, receipt identifiers are unique only within
that bundle. On cross-month reads, the dashboard and AI full-sales analyses
use the same monthly namespacing rule before grouping or counting receipts.
Unscoped source identifiers are not rewritten; missing values are not
converted to receipts.

## Cache TTL summary

| Cache | Default |
|---|---:|
| HTTP dashboard payload | 900 seconds |
| Current POS month | 6 hours |
| Historical POS month | 30 days |
| Minimum force-refresh interval | 6 hours |

`refresh=1` bypasses the HTTP payload cache and requests a data refresh. The
monthly refresh floor still applies, so a very recent download can be reused.

## Offline prewarmed data

The repository bundles sanitized Parquet months under
`prewarmed_cache/pospal-months/`. They are the offline demo source. The data
layer can run without POS credentials only for months present in that cache.

## Synthetic SQLite data

`data/mock/generate_mock_data.py` generates seeded monthly SQLite databases for
standalone exploration and data-shape testing. It is not called by the dashboard
or the agent, and it is not a runtime fallback.

Local financial parameters are loaded from the `financial` table through
`modules/database.py` and `modules/financial.py`. If no usable table exists, the
financial helper applies documented defaults. On Vercel, `DASHBOARD_FIXED_COST`,
`DASHBOARD_RAW_MATERIAL_RATIO`, and `DASHBOARD_OPERATING_RATIO` replace SQLite.

## Standalone ingestion utility

`data_scrapy.py` can download and parse POS reports outside the dashboard. The
default path uses the POS Web API. An optional Selenium path remains for legacy
portals but is not installed by `requirements.txt`; it is not reproducible from
the default dependency set.

## Operational boundaries

- No scheduler, lineage service, or warehouse is included.
- Cache state is process-local; Vercel instances do not share it.
- POS exports depend on external portal behavior and quota.
- Failed refreshes are not transactional.
- Long date ranges can require multiple monthly downloads and may be slow on a
  cold cache.
