"""Small process-local ledger for the AI context behind a rendered dashboard.

Never store raw POS rows here. Only retain the inputs used by the dashboard
summary builder and its metric provenance. A process restart invalidates IDs.
"""
from collections import OrderedDict
from datetime import date
from hashlib import blake2b
import json
import math
import secrets
from threading import Lock
from time import monotonic


def _daily_evidence(payload, limit=31):
    """Keep only observed daily aggregates for explicitly verified metrics."""
    quality = payload.get("metricQuality") or {}
    fields = {
        key: column for key, column in (("revenue", "实收金额"), ("orders", "订单笔数"))
        if (quality.get(key) or {}).get("status") in ("available", "empty")
    }
    daily = payload.get("daily") or []
    if not fields or not isinstance(daily, list):
        return []
    by_day, duplicate_days = {}, set()
    for row in daily:
        if not isinstance(row, dict):
            continue
        day = row.get("日期")
        try:
            if date.fromisoformat(day).isoformat() != day:
                continue
        except (ValueError, TypeError):
            continue
        if day in by_day:
            duplicate_days.add(day)
        evidence = by_day.setdefault(day, {"date": day})
        for key, column in fields.items():
            value = row.get(column)
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            if key == "orders":
                if value < 0 or value != int(value):
                    continue
                value = int(value)
            evidence[key] = value
    values = [by_day[day] for day in sorted(by_day) if day not in duplicate_days and len(by_day[day]) > 1]
    return values[-limit:]


class SnapshotLedger:
    def __init__(self, limit=32, ttl_seconds=1800, clock=monotonic):
        self._limit = limit
        self._ttl = ttl_seconds
        self._clock = clock
        self._salt = secrets.token_bytes(16)
        self._items = OrderedDict()
        self._lock = Lock()

    def remember(self, payload):
        projection = {key: payload[key] for key in (
            "meta", "kpis", "kpiDeltas", "efficiency", "metricQuality", "revenueDiagnosis",
        ) if key in payload}
        for key, limit in (("alerts", 6), ("topProducts", 8), ("categoryMargin", 6),
                           ("weekdayPattern", 7), ("slowMovers", 5)):
            if key in payload:
                projection[key] = (payload[key] or [])[:limit]
        daily_evidence = _daily_evidence(payload)
        if daily_evidence:
            projection["dailyEvidence"] = daily_evidence
        # JSON freezes nested values: later refreshes cannot alter old versions.
        frozen = json.dumps(projection, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":")).encode()
        key = blake2b(frozen, key=self._salt, digest_size=16).hexdigest()
        with self._lock:
            self._items[key] = (self._clock() + self._ttl, frozen)
            self._items.move_to_end(key)
            if len(self._items) > self._limit:
                self._items.popitem(last=False)
        return key

    def read(self, key):
        if not isinstance(key, str):
            return None
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            if self._clock() >= item[0]:
                del self._items[key]
                return None
            frozen = item[1]
        result = json.loads(frozen)
        result["meta"] = {**(result.get("meta") or {}), "snapshotId": key}
        return result
