"""Model evidence is bounded, exact and copied from the server snapshot."""
from datetime import date, timedelta

from modules.ai_assistant import build_context_from_payload
from modules.dashboard_snapshots import SnapshotLedger
from modules.demo_dashboard import get_sample_dashboard


def test_public_july_snapshot_supplies_actual_midpoint_evidence():
    ledger = SnapshotLedger()
    payload = get_sample_dashboard()
    snap = ledger.read(ledger.remember(payload))
    evidence = build_context_from_payload(snap)
    assert "2026-07-16：实收 ¥6,156.39" in evidence
    assert "为保持前后等长，2026-07-16 未纳入比较" in evidence
    assert "未列日期不能推为零" in evidence
    assert len(snap["dailyEvidence"]) == 31
    assert all(set(row) <= {"date", "revenue", "orders"} for row in snap["dailyEvidence"])


def test_daily_snapshot_keeps_latest_31_observed_days_and_uses_quality_per_metric():
    begin = date(2026, 1, 1)
    daily = [
        {"日期": (begin + timedelta(days=n)).isoformat(), "实收金额": 105.05, "订单笔数": 3,
         "会员号": "private-fixture", "净利润估算": 995}
        for n in range(40) if n != 38
    ]
    daily.extend([{"日期":"2026-02-13","实收金额":"not-a-number","订单笔数":True},
                  {"日期":"2026-02-30","实收金额":0,"订单笔数":0}])
    payload = {"daily": list(reversed(daily)), "metricQuality": {
        "revenue": {"status": "invalid"}, "orders": {"status": "available"},
    }}
    ledger = SnapshotLedger()
    sid = ledger.remember(payload)
    snap = ledger.read(sid)
    assert len(snap["dailyEvidence"]) == 31
    assert snap["dailyEvidence"][0]["date"] == "2026-01-09"
    assert snap["dailyEvidence"][-1] == {"date": "2026-02-09", "orders": 3}
    assert not any(row["date"] == "2026-02-08" for row in snap["dailyEvidence"])
    assert not any("revenue" in row for row in snap["dailyEvidence"])
    assert "private-fixture" not in repr(snap)
    assert "实收 ¥105.05" not in build_context_from_payload(snap)
    daily[-3]["订单笔数"] = 99
    assert ledger.read(sid) == snap


def test_day_evidence_keeps_verified_zero_and_negative_receipts():
    quality = {key:{"status":"available"} for key in ("revenue","orders")}
    ledger = SnapshotLedger()
    snap = ledger.read(ledger.remember({"metricQuality":quality,"daily":[
        {"日期":"2026-01-01","实收金额":0,"订单笔数":2},
        {"日期":"2026-01-02","实收金额":-10.25,"订单笔数":1},
    ]}))
    summary = build_context_from_payload(snap)
    assert "2026-01-01：实收 ¥0.00，订单 2 笔" in summary
    assert "2026-01-02：实收 ¥-10.25，订单 1 笔" in summary
