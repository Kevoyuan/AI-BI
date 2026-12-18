"""Offline diagnostic math and HTTP snapshot contract, using no POS credentials."""
from pathlib import Path

import pandas as pd
import pytest


COMPARISON = {
    "baseline": {"dateFrom": "2026-07-01", "dateTo": "2026-07-01"},
    "current": {"dateFrom": "2026-07-02", "dateTo": "2026-07-02"},
}


def test_decomposition_signed_contributions_and_rounding():
    from modules.revenue_diagnosis import diagnose_revenue_change
    res = diagnose_revenue_change(COMPARISON, {
        "baseline": {"revenue": 123.11, "orders": 11},
        "current": {"revenue": 123.24, "orders": 10},
    })
    assert res["status"] == "ready"
    assert res["change"] == {"revenue": 0.13, "orders": -1, "avgTicket": 1.13}
    assert res["drivers"] == {"orders": -11.76, "avgTicket": 11.89, "primary": "avgTicket"}
    assert res["comparison"] == COMPARISON


def test_zero_orders_refuses_but_zero_revenue_with_orders_is_valid():
    from modules.revenue_diagnosis import diagnose_revenue_change
    baseline = {"revenue": 0, "orders": 0}
    current = {"revenue": 100, "orders": 10}
    res = diagnose_revenue_change(COMPARISON, {"baseline": baseline, "current": current})
    assert (res["status"], res["reason"]) == ("unavailable", "no_orders")
    assert res["metrics"]["baseline"]["avgTicket"] is None
    assert res["drivers"]["orders"] is None
    baseline["orders"] = 10
    res = diagnose_revenue_change(COMPARISON, {"baseline": baseline, "current": current})
    assert res["status"] == "ready"
    assert res["drivers"]["avgTicket"] == 100
    assert res["drivers"]["orders"] == 0


def test_diagnosis_matches_bundled_july_weights_and_dashboard_deltas():
    from modules.dashboard_api import DashboardQuery, build_dashboard_payload
    from modules.pospal_live_data import LivePospalData

    sales = pd.read_parquet(Path("prewarmed_cache/pospal-months/2026-07/sales.parquet"))
    live = LivePospalData(sales=sales, **{key: pd.DataFrame() for key in ("loss", "cards", "cards_detail", "sales_detail")})
    payload = build_dashboard_payload(live, DashboardQuery(2026, 7))
    res = payload["revenueDiagnosis"]
    assert res["status"] == "ready"
    assert res["comparison"] == payload["kpiDeltas"]["comparison"]
    for key, period in res["comparison"].items():
        days = pd.to_datetime(sales["日期"]).dt.strftime("%Y-%m-%d")
        selected = sales.loc[days.between(period["dateFrom"], period["dateTo"])]
        assert res["metrics"][key]["orders"] == selected["流水号"].nunique()
        assert res["metrics"][key]["revenue"] == pytest.approx(selected["实收金额"].sum(), abs=0.005)
    assert round(res["drivers"]["orders"] + res["drivers"]["avgTicket"], 2) == res["change"]["revenue"]


def test_missing_previous_and_quality_failure_leave_no_attribution():
    from modules.dashboard_api import DashboardQuery, build_dashboard_payload
    from modules.pospal_live_data import LivePospalData

    sales = pd.read_parquet(Path("prewarmed_cache/pospal-months/2026-07/sales.parquet"))
    live = LivePospalData(sales=sales, **{key: pd.DataFrame() for key in ("loss", "cards", "cards_detail", "sales_detail")})
    day = DashboardQuery(2026, 7, "2026-07-01", "2026-07-01")
    rec = build_dashboard_payload(live, day)["revenueDiagnosis"]
    assert rec["status"] == "unavailable"
    assert rec["reason"] == "missing_previous_day"
    assert rec["drivers"]["orders"] is None

    live.metric_quality["revenue"] = {"status": "invalid", "report": "sales", "verification": "raw_report"}
    rec = build_dashboard_payload(live, DashboardQuery(2026, 7))["revenueDiagnosis"]
    assert rec["status"] == "unavailable"
    assert rec["reason"] == "unverified_metric"
    assert rec["metrics"]["baseline"]["revenue"] is None


def test_http_reads_exact_snapshot_and_refuses_expired(monkeypatch):
    from modules.dashboard_snapshots import SnapshotLedger
    from modules.revenue_diagnosis import diagnose_revenue_change
    from test_ai_server import _request
    import web_dashboard_server as server
    from threading import Thread
    import json

    seconds = [0]
    ledger = SnapshotLedger(ttl_seconds=2, clock=lambda: seconds[0])
    monkeypatch.setattr(server, "DASHBOARD_SNAPSHOTS", ledger)

    def serve_dashboard(*args, **kwargs):
        return "ready", {
            "meta": {"range": "2026-07-02", "generatedAt": "2026-07-03 00:01:00"},
            "revenueDiagnosis": diagnose_revenue_change(COMPARISON, pair),
        }

    pair = {"baseline": {"revenue": 100, "orders": 10}, "current": {"revenue": 200, "orders": 20}}
    monkeypatch.setattr(server, "get_cached_dashboard", serve_dashboard)
    http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.DashboardHandler)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        port = http.server_address[1]
        _, data = _request(port, "GET", "/api/dashboard?year=2026&month=7")
        first = json.loads(data)
        pair["current"]["revenue"] = 2000
        _, data = _request(port, "GET", "/api/dashboard?year=2026&month=7")
        second = json.loads(data)
        assert first["snapshotId"] != second["snapshotId"]
        dx = "/api/dashboard/diagnosis?snapshotId=" + first["snapshotId"]
        status, data = _request(port, "GET", dx)
        assert status == 200
        assert json.loads(data) == {**first["revenueDiagnosis"], "snapshotId": first["snapshotId"]}
        status, _ = _request(port, "GET", "/api/dashboard/diagnosis")
        assert status == 400
        seconds[0] = 2
        status, data = _request(port, "GET", dx)
        assert status == 409 and json.loads(data)["code"] == "snapshot_expired"
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=2)


def test_pinned_ai_context_includes_the_same_driver_values():
    from modules.ai_assistant import build_context_from_payload
    from modules.dashboard_snapshots import SnapshotLedger
    from modules.revenue_diagnosis import diagnose_revenue_change
    ledger = SnapshotLedger()
    d = diagnose_revenue_change(COMPARISON, {
        "baseline": {"revenue": 100, "orders": 10},
        "current": {"revenue": 200, "orders": 20},
    })
    key = ledger.remember({"meta": {"range": "2026-07-02"}, "revenueDiagnosis": d})
    text = build_context_from_payload(ledger.read(key))
    assert "不是因果" in text
    assert "订单数贡献 +100.00 元" in text
    assert "客单价贡献 +0.00 元" in text
