"""Small process-local ledger for the AI context behind a rendered dashboard.

Never store raw POS rows here. Only retain the inputs used by the dashboard
summary builder and its metric provenance. A process restart invalidates IDs.
"""
from collections import OrderedDict
from hashlib import blake2b
import json
import secrets
from threading import Lock
from time import monotonic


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
