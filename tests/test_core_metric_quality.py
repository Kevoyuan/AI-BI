from pathlib import Path

import pandas as pd
import pytest

from modules.dashboard_api import DashboardQuery, _concat_live_data, build_dashboard_payload
from modules.pospal_live_data import (
    _load_disk_cache,
    _save_disk_cache,
    load_report_directory,
)

_SALE_FIELDS = ["销售时间", "流水号", "实收金额", "商品分类", "商品名称", "商品总价", "销售数量"]
_LOSS_FIELDS = ["序号", "审核时间", "报损金额"]


def _write_sales(path, *, amount=0, serial="A1", headers_only=False):
    items = [] if headers_only else [["2026-07-14 08:00", serial, amount, "面包", "吐司", 20, 1]]
    pd.DataFrame(items, columns=_SALE_FIELDS).to_excel(path / "商品销售流水.xlsx", index=False)


def _write_loss(path, *, amount=0, headers_only=False):
    items = [] if headers_only else [["1", "2026-07-14 09:00", amount]]
    workbook = path / "sample.xlsx"
    pd.DataFrame(items, columns=_LOSS_FIELDS).to_excel(workbook, index=False)
    workbook.replace(path / "商品报损记录.xls")


def _payload(live):
    return build_dashboard_payload(live, DashboardQuery(2026, 7))


def test_missing_reports_are_not_revenue_or_loss_zero(tmp_path):
    payload = _payload(load_report_directory(tmp_path))
    for kpi in ("revenue", "orders", "avgTicket", "loss"):
        assert payload["kpis"][kpi] is None
        assert payload["metricQuality"][kpi]["status"] == "missing"


def test_invalid_amount_is_not_zero_but_valid_order_count_remains_available(tmp_path):
    _write_sales(tmp_path, amount="damaged amount")
    _write_loss(tmp_path, headers_only=True)
    payload = _payload(load_report_directory(tmp_path))
    assert payload["kpis"]["revenue"] is None
    assert payload["metricQuality"]["revenue"]["status"] == "invalid"
    assert payload["kpis"]["avgTicket"] is None
    assert payload["kpis"]["orders"] == 1
    assert payload["metricQuality"]["orders"]["status"] == "available"
    assert payload["metricQuality"]["loss"]["status"] == "empty"
    assert payload["kpis"]["loss"] == 0


def test_valid_zero_is_distinct_from_empty_report(tmp_path):
    _write_sales(tmp_path)
    _write_loss(tmp_path)
    payload = _payload(load_report_directory(tmp_path))
    for kpi in ("revenue", "avgTicket", "loss"):
        assert payload["kpis"][kpi] == 0
        assert payload["metricQuality"][kpi]["status"] == "available"

    _write_sales(tmp_path, headers_only=True)
    _write_loss(tmp_path, headers_only=True)
    payload = _payload(load_report_directory(tmp_path))
    for kpi in ("revenue", "orders", "loss"):
        assert payload["kpis"][kpi] == 0
        assert payload["metricQuality"][kpi]["status"] == "empty"
    assert payload["metricQuality"]["avgTicket"]["status"] == "not_applicable"
    assert payload["kpis"]["avgTicket"] is None


def test_signed_refund_and_multiple_lines_keep_net_revenue_and_order_grain(tmp_path):
    pd.DataFrame([
        ["2026-07-14 08:00", "A1", 60, "面包", "吐司", 60, 1],
        ["2026-07-14 08:01", "A1", 20, "面包", "吐司", 20, 1],
        ["2026-07-14 09:00", "A2", -15, "面包", "吐司", -15, -1],
    ], columns=_SALE_FIELDS).to_excel(tmp_path / "商品销售流水.xlsx", index=False)
    payload = _payload(load_report_directory(tmp_path))
    assert payload["kpis"]["revenue"] == 65
    assert payload["kpis"]["orders"] == 2  # unique source transaction IDs, including the refund row
    assert payload["kpis"]["avgTicket"] == 32.5


def test_unreadable_report_is_invalid_not_empty(tmp_path):
    _write_sales(tmp_path, amount=20)
    (tmp_path / "商品报损记录.xls").write_bytes(b"not a workbook")
    payload = _payload(load_report_directory(tmp_path))
    assert payload["metricQuality"]["loss"]["status"] == "invalid"
    assert payload["kpis"]["loss"] is None
    assert payload["kpis"]["revenue"] == 20


def test_source_quality_survives_parquet_restart(tmp_path, monkeypatch):
    monkeypatch.setattr("modules.pospal_live_data.REPORT_CACHE_DIR", tmp_path / "cache")
    _write_sales(tmp_path, amount="damaged amount")
    _write_loss(tmp_path, headers_only=True)
    assert _save_disk_cache(2026, 7, 0, load_report_directory(tmp_path))
    _, bundle, _ = _load_disk_cache(2026, 7)
    payload = _payload(bundle)
    assert payload["metricQuality"]["revenue"]["status"] == "invalid"
    assert payload["metricQuality"]["loss"]["status"] == "empty"


def test_public_cross_month_bundle_uses_separate_order_namespaces(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr("modules.pospal_live_data.PROJECT_ROOT", root)
    monkeypatch.setattr("modules.pospal_live_data.REPORT_CACHE_DIR", tmp_path)
    june = _load_disk_cache(2026, 6)[1]
    july = _load_disk_cache(2026, 7)[1]
    merged = _concat_live_data([june, july])
    payload = build_dashboard_payload(merged, DashboardQuery(2026, 6, "2026-06-01", "2026-07-31"))
    expected_orders = june.sales["流水号"].nunique() + july.sales["流水号"].nunique()
    assert expected_orders == 11421
    assert payload["kpis"]["orders"] == expected_orders
    assert payload["kpis"]["avgTicket"] == pytest.approx(payload["kpis"]["revenue"] / expected_orders)
    assert payload["kpis"]["loss"] is None
    assert payload["metricQuality"]["loss"]["status"] == "unverified"
    assert payload["meta"]["sourceKind"] == "bundled_sample"
    assert payload["meta"]["source"] == "脱敏样本"
    assert payload["meta"]["currency"] == "CNY"
    assert payload["meta"]["storeTimezone"]
    assert [item["period"] for item in payload["meta"]["dataSources"]] == ["2026-06", "2026-07"]
    assert all(item["capturedAt"] for item in payload["meta"]["dataSources"])


def test_report_namespaces_preserve_sales_detail_joins(tmp_path, monkeypatch):
    from modules.pospal_live_data import LivePospalData

    monkeypatch.setattr("modules.pospal_live_data.REPORT_CACHE_DIR", tmp_path)
    sales = pd.DataFrame({"流水号": ["ORIGINAL-1", "ORIGINAL-1", "ORIGINAL-2"]})
    detail = pd.DataFrame({"流水号": ["ORIGINAL-1", "ORIGINAL-2"]})
    empty = pd.DataFrame()
    live = LivePospalData(sales, empty, empty, empty, detail)
    for month in (6, 7):
        assert _save_disk_cache(2026, month, 0, live)
    first, second = (_load_disk_cache(2026, month)[1] for month in (6, 7))
    joined = _concat_live_data([first, second])
    assert joined.sales["流水号"].nunique() == 4
    assert len(joined.sales.merge(joined.sales_detail, on="流水号")) == 6
    assert _concat_live_data([live, live]).sales["流水号"].nunique() == 2
