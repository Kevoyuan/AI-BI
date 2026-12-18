"""Regression tests for the dashboard / AI hand-off. No POS or model calls."""
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, ".")
import web_dashboard_server as server


def dashboard(amount, label="2026-03-07"):
    return {"meta": {"range": label, "generatedAt": "2026-03-07 12:00:00"},
            "kpis": {"revenue": amount}, "raw": [{"transaction": "never retained"}]}


def serve(monkeypatch, payload):
    monkeypatch.setattr(server, "get_cached_dashboard", lambda *a, **k: ("ready", payload))
    handler = Mock()
    server.DashboardHandler._handle_dashboard_api(handler, "from=2026-03-07&to=2026-03-07")
    return handler._send_json.call_args.args[0]


def prepare(**kwargs):
    handler = Mock()
    result = server.DashboardHandler._prepare_ai_request(handler, {"question": "营收？", **kwargs})
    if result is None:
        return handler._send_json.call_args.kwargs["status"], handler._send_json.call_args.args[0]
    return 200, result[1]


def test_two_dashboard_generations_same_second_are_immutable(monkeypatch):
    first_payload = dashboard(123)
    first = serve(monkeypatch, first_payload)["snapshotId"]
    assert serve(monkeypatch, first_payload)["snapshotId"] == first
    first_payload["kpis"]["revenue"] = 456
    second = serve(monkeypatch, first_payload)["snapshotId"]
    assert first != second
    monkeypatch.setattr(server, "_get_cached_payload", lambda *a, **k: pytest.fail("read mutable cache"))
    assert "123" in prepare(range="2026-03-07", snapshotId=first)[1]
    assert "456" in prepare(range="2026-03-07", snapshotId=second)[1]
    assert prepare(range="2026-03-08", snapshotId=first)[0] == 409


def test_unknown_snapshot_is_not_silently_refetched(monkeypatch):
    monkeypatch.setattr(server, "_get_cached_payload", lambda *a, **k: pytest.fail("unexpected refetch"))
    status, data = prepare(snapshotId="unknown", range="2026-03-07", payload=dashboard(333))
    assert status == 409 and data["code"] == "snapshot_expired"
    assert "刷新" in data["error"]


def test_legacy_single_day_is_resolved_exactly(monkeypatch):
    seen = []
    def fetch(q, refresh=False):
        seen.append(q)
        return dashboard(321)
    monkeypatch.setattr(server, "_get_cached_payload", fetch)
    assert "321" in prepare(range="2026-03-07")[1]
    assert len(seen) == 1 and seen[0].date_from == seen[0].date_to == "2026-03-07"


def test_unavailable_explicit_range_never_uses_default_month(monkeypatch):
    calls = []
    def missing(q, refresh=False):
        calls.append(q.label())
        raise RuntimeError("cold")
    monkeypatch.setattr(server, "_get_cached_payload", missing)
    assert prepare(range="2026-03-07", payload=dashboard(999, "2026-04"))[0] == 409
    assert calls == ["2026-03-07"]


@pytest.mark.parametrize("label", ["???", "2026-02-31", "2026-13", "2026-03-08 → 2026-03-07"])
def test_invalid_explicit_range_has_no_fallback(monkeypatch, label):
    monkeypatch.setattr(server, "_get_cached_payload", lambda *a, **k: pytest.fail("invalid range fetched"))
    assert prepare(range=label)[0] == 422


def test_snapshot_ledger_expiration_eviction_and_restart():
    from modules.dashboard_snapshots import SnapshotLedger
    now = [0]
    ledger = SnapshotLedger(limit=2, ttl_seconds=10, clock=lambda: now[0])
    a, b, c = [ledger.remember(dashboard(i)) for i in range(3)]
    assert ledger.read(a) is None
    assert "raw" not in ledger.read(b)
    assert ledger.read(c)["kpis"]["revenue"] == 2
    assert SnapshotLedger().remember(dashboard(2)) != c
    now[0] = 10
    assert ledger.read(c) is None


def test_snapshot_preserves_quality_and_comparison_evidence():
    from modules.dashboard_snapshots import SnapshotLedger
    ledger = SnapshotLedger()
    payload = dashboard(42)
    payload["metricQuality"] = {"revenue": {"status": "estimated"}}
    payload["kpiDeltas"] = {"revenue": {"change": 0.1}}
    key = ledger.remember(payload)
    snapshot = ledger.read(key)
    assert snapshot["metricQuality"] == payload["metricQuality"]
    assert snapshot["kpiDeltas"] == payload["kpiDeltas"]
    assert snapshot["meta"] == {**payload["meta"], "snapshotId": key}
    payload["metricQuality"]["revenue"]["status"] = "observed"
    assert ledger.remember(payload) != key
