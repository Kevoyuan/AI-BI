"""Low-latency dashboard payload cache with startup prewarm.

Why this exists
---------------
WeChat's ``wx.cloud.callContainer`` gateway aborts a request after roughly
15 seconds (error ``102002 请求超时``). A cold ``/api/dashboard`` call has to
log in to PosPal, download six reports, parse Excel files and hit the weather
API — comfortably beyond that budget. Anything that blocks a request on the
full pipeline will time out in the mini program.

Strategy
--------
* keep a process-wide payload cache keyed by dashboard query;
* serve whatever exists **instantly** — a fresh entry as ``ready``, an expired
  copy as ``stale`` — and do the expensive refresh in a background thread;
* return ``building`` (HTTP 202) when nothing exists yet so the client polls
  instead of hitting the gateway timeout;
* warm the hot queries in a background thread as soon as the process starts,
  so by the time a user opens the mini program the data is already there.

A background build is two-phase: it first builds from the (possibly expired)
disk cache to get provisional numbers on screen, then performs the real
PosPal download in the same thread.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Tuple

from modules.dashboard_api import DashboardQuery, get_dashboard_payload


logger = logging.getLogger("dashboard")

# A payload older than this is served immediately but refreshed in background.
PAYLOAD_TTL_SECONDS = int(os.environ.get("POSPAL_DASHBOARD_CACHE_TTL", "900"))
# Minimum gap between background refresh attempts (prevents refresh storms).
MIN_REBUILD_INTERVAL_SECONDS = int(
    os.environ.get("DASHBOARD_MIN_REBUILD_INTERVAL", "60")
)
# How long a request may wait for the very first build before falling back to
# HTTP 202. Kept well under the ~15s WeChat gateway ceiling.
SYNC_BUILD_WAIT_SECONDS = float(
    os.environ.get("DASHBOARD_SYNC_BUILD_WAIT", "8")
)
# Upper bound on cached queries. Keys include an arbitrary date range, so an
# unbounded table would let crafted requests grow process memory without limit.
MAX_ENTRIES = int(
    os.environ.get("POSPAL_DASHBOARD_CACHE_MAX_ENTRIES", "32")
)

READY = "ready"
STALE = "stale"
BUILDING = "building"
ERROR = "error"


@dataclass
class _Entry:
    query: DashboardQuery
    payload: dict | None = None
    built_at: float = 0.0
    stale: bool = False
    error: str | None = None
    building: bool = False
    last_attempt_at: float = 0.0
    # Signalled as soon as *some* payload is available (even a stale one), so a
    # first request can wait for the cheap phase instead of the whole download.
    first_ready: threading.Event = field(default_factory=threading.Event)


_lock = threading.RLock()
_entries: Dict[Tuple[int, int, str | None, str | None], _Entry] = {}
_prewarm_started = False
_last_build_seconds: float = 0.0


def _key(query: DashboardQuery) -> Tuple[int, int, str | None, str | None]:
    return (query.year, query.month, query.date_from, query.date_to)


def _prune_locked() -> None:
    """Keep ``_entries`` bounded. Caller must hold ``_lock``.

    Evicts entries that never produced a payload first, then the least recently
    built ones. Entries with an in-flight build are preserved so polling clients
    do not lose the 202 handshake they are waiting on.
    """
    overflow = len(_entries) - max(1, MAX_ENTRIES)
    if overflow <= 0:
        return
    removable = [
        (key, entry) for key, entry in _entries.items() if not entry.building
    ]
    removable.sort(key=lambda item: (item[1].payload is not None, item[1].built_at))
    for key, _ in removable[:overflow]:
        _entries.pop(key, None)


def _view(entry: _Entry) -> dict:
    """Shallow-copy the cached payload so per-request metadata is isolated."""
    return dict(entry.payload) if entry.payload is not None else {}


def get_cached(query: DashboardQuery) -> dict | None:
    """Return a cached payload if one exists, never triggering a build."""
    with _lock:
        entry = _entries.get(_key(query))
        if entry is None or entry.payload is None:
            return None
        return _view(entry)


def _fixed_sample(payload: dict | None) -> bool:
    return (
        (payload or {}).get("meta", {}).get("sourceKind") == "bundled_sample"
        and not (os.environ.get("POSPAL_USER", "").strip() and os.environ.get("POSPAL_PASSWORD"))
    )


def get(
    query: DashboardQuery,
    *,
    refresh: bool = False,
    wait_seconds: float | None = SYNC_BUILD_WAIT_SECONDS,
) -> Tuple[str, dict | None]:
    """Return ``(state, payload)`` for a dashboard query.

    ``payload`` is ``None`` only when state is ``building`` (respond 202 and
    let the client poll) or ``error``.
    """
    key = _key(query)
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            entry = _Entry(query=query)
            _entries[key] = entry
            _prune_locked()
        now = time.time()

        if _fixed_sample(entry.payload):
            return STALE, _view(entry)

        if refresh:
            # Pull-to-refresh: return the current numbers right away and let
            # the background thread swap in fresh ones.
            _maybe_spawn(key, entry, query, force_refresh=True, now=now)
            if entry.payload is not None:
                return STALE, _view(entry)
            return BUILDING, None

        if entry.building:
            if entry.payload is not None:
                return STALE, _view(entry)
            return BUILDING, None

        if entry.payload is not None:
            expired = entry.stale or (now - entry.built_at) >= PAYLOAD_TTL_SECONDS
            if expired:
                _maybe_spawn(key, entry, query, force_refresh=False, now=now)
                return STALE, _view(entry)
            return READY, _view(entry)

        if entry.error and (now - entry.last_attempt_at) < MIN_REBUILD_INTERVAL_SECONDS:
            return ERROR, None

        thread = _maybe_spawn(key, entry, query, force_refresh=False, now=now)

    # First paint: wait for the cheap (provisional) build, not for the whole
    # thread — the thread keeps running to do the real PosPal download.
    if thread is not None and wait_seconds:
        entry.first_ready.wait(timeout=wait_seconds)
        with _lock:
            current = _entries.get(key)
            if current is not None and current.payload is not None:
                return (STALE if current.stale else READY), _view(current)
    with _lock:
        current = _entries.get(key)
        if current is None or current.payload is None:
            return (ERROR, None) if (current and current.error) else (BUILDING, None)
        return (STALE if current.stale else READY), _view(current)


def _maybe_spawn(
    key,
    entry: _Entry,
    query: DashboardQuery,
    *,
    force_refresh: bool,
    now: float,
) -> threading.Thread | None:
    """Start a background build unless one is already running or recent."""
    if entry.building:
        return None
    if (
        not force_refresh
        and entry.payload is not None
        and (now - entry.last_attempt_at) < MIN_REBUILD_INTERVAL_SECONDS
    ):
        return None
    entry.building = True
    entry.last_attempt_at = now
    thread = threading.Thread(
        target=_build,
        args=(key, query, force_refresh),
        name=f"dashboard-build-{key[0]}-{key[1]}",
        daemon=True,
    )
    thread.start()
    return thread


def _store(key, query: DashboardQuery, payload: dict, stale: bool) -> None:
    global _last_build_seconds
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            entry = _Entry(query=query)
            _entries[key] = entry
            _prune_locked()
        entry.payload = payload
        entry.built_at = time.time()
        entry.stale = stale
        entry.error = None
        entry.first_ready.set()


def _build(
    key,
    query: DashboardQuery,
    force_refresh: bool,
) -> None:
    """Build a payload in the background (provisional first, then authoritative)."""
    global _last_build_seconds
    started = time.time()
    try:
        payload = get_dashboard_payload(
            query, force_refresh=force_refresh, allow_stale=True
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the client as an error
        logger.exception("看板数据构建失败: %s", query.label())
        with _lock:
            entry = _entries.get(key)
            if entry is not None:
                entry.building = False
                entry.error = str(exc)
        return

    stale = bool(payload.get("meta", {}).get("dataStale"))
    _store(key, query, payload, stale)
    _last_build_seconds = time.time() - started
    logger.info(
        "看板缓存就绪 %s（%.1fs, stale=%s）", query.label(), _last_build_seconds, stale
    )

    if not stale or force_refresh or _fixed_sample(payload):
        with _lock:
            entry = _entries.get(key)
            if entry is not None:
                entry.building = False
        return

    # Phase 2: provisional numbers are on screen, now do the real download.
    try:
        fresh = get_dashboard_payload(query, force_refresh=True)
        fresh_is_stale = bool(fresh.get("meta", {}).get("dataStale"))
        _store(key, query, fresh, fresh_is_stale)
        _last_build_seconds = time.time() - started
        logger.info("看板后台刷新结束 %s（%.1fs, stale=%s）", query.label(), _last_build_seconds, fresh_is_stale)
    except Exception as exc:  # noqa: BLE001
        logger.warning("看板后台刷新失败，保留陈旧数据 %s: %s", query.label(), exc)
        with _lock:
            entry = _entries.get(key)
            if entry is not None:
                entry.error = str(exc)
    finally:
        with _lock:
            entry = _entries.get(key)
            if entry is not None:
                entry.building = False


def start_background_prewarm(
    presets: tuple[str, ...] = ("month", "today", "week"),
    *,
    delay_seconds: float = 1.0,
) -> None:
    """Warm the hot dashboard queries right after the process starts."""
    global _prewarm_started
    with _lock:
        if _prewarm_started:
            return
        _prewarm_started = True

    def _run() -> None:
        if delay_seconds:
            time.sleep(delay_seconds)
        for preset in presets:
            try:
                query = DashboardQuery.from_preset(preset)
            except Exception:  # noqa: BLE001 - never let prewarm kill startup
                logger.exception("预热查询构造失败: %s", preset)
                continue
            try:
                # wait_seconds=0 → spawn only, never block the caller.
                get(query, wait_seconds=0)
            except Exception:  # noqa: BLE001
                logger.exception("预热失败: %s", preset)

    threading.Thread(target=_run, name="dashboard-prewarm", daemon=True).start()
    logger.info("看板后台预热已启动: %s", ", ".join(presets))


def warmup_status() -> dict:
    """Diagnostics for ``/healthz``: what is cached and how fresh it is."""
    now = time.time()
    with _lock:
        items = []
        for key, entry in _entries.items():
            items.append(
                {
                    "query": entry.query.label(),
                    "state": (
                        ERROR
                        if entry.payload is None
                        else (
                            STALE
                            if entry.stale
                            else (BUILDING if entry.building else READY)
                        )
                    ),
                    "building": entry.building,
                    "ageSeconds": (
                        round(now - entry.built_at, 1) if entry.payload is not None else None
                    ),
                    "ttlSeconds": PAYLOAD_TTL_SECONDS,
                    "error": entry.error,
                }
            )
        return {
            "payloadTtlSeconds": PAYLOAD_TTL_SECONDS,
            "prewarmStarted": _prewarm_started,
            "lastBuildSeconds": round(_last_build_seconds, 1),
            "entries": items,
        }
