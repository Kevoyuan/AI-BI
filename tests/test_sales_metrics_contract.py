from datetime import date

import pandas as pd

from modules.analysis_tools import query_product_sales
from modules.dashboard_api import _build_kpis


def test_product_and_dashboard_share_signed_sales_metrics(monkeypatch):
    sales = pd.DataFrame({
        "商品名称": ["测试商品"] * 3,
        "流水号": ["june:a", "june:a", "july:a"],
        "销售数量": [1.5, 0.25, -0.5],
        "实收金额": [10.50, 2.00, -3.25],
        "日期": [date(2026, 6, 1), date(2026, 6, 1), date(2026, 7, 1)],
    })
    monkeypatch.setattr("modules.analysis_tools._fetch_sales_full_window", lambda *_: sales)
    monkeypatch.setattr("modules.analysis_tools._fetch_loss_full_window", lambda *_: pd.DataFrame())
    dashboard = _build_kpis(sales, pd.DataFrame(), pd.DataFrame(), pd.DataFrame())
    product = query_product_sales("测试商品", "2026-06~2026-07")
    assert product["total_quantity"] == dashboard["quantity"] == 1.25
    assert product["total_revenue"] == dashboard["revenue"] == 9.25
    assert product["order_count"] == dashboard["orders"] == 2
    assert product["name_breakdown"][0]["quantity"] == 1.25
    assert product["monthly_breakdown"][-1]["quantity"] == -0.5


def test_missing_ids_and_malformed_amount_are_not_estimated(monkeypatch):
    sales = pd.DataFrame({
        "商品名称": ["测试商品", "测试商品"],
        "销售数量": [1.25, -1.25],
        "实收金额": ["unknown", 0.0],
        "日期": [date(2026, 7, 1), date(2026, 7, 1)],
    })
    monkeypatch.setattr("modules.analysis_tools._fetch_sales_full_window", lambda *_: sales)
    monkeypatch.setattr("modules.analysis_tools._fetch_loss_full_window", lambda *_: pd.DataFrame())
    result = query_product_sales("测试商品", "2026-07")
    assert result["total_quantity"] == 0
    assert result["total_revenue"] is None
    assert result["order_count"] is None
    assert result["avg_price"] is None
    assert result["metric_quality"] == {"revenue": "invalid_values", "orders": "missing_column"}


def test_product_lookup_does_not_trust_normalized_values_from_failed_raw_checks(monkeypatch):
    from types import SimpleNamespace
    from modules import analysis_tools as tools

    sales = pd.DataFrame({
        "商品名称": ["测试商品"],
        "流水号": ["masked"],
        "实收金额": [0.0],  # Legacy normalization already replaced the bad value.
        "销售数量": [1.5],
        "销售时间": [pd.Timestamp("2026-07-01")],
    })
    live = SimpleNamespace(
        sales=sales, order_namespace="2026-07",
        metric_quality={"revenue": {"status": "invalid"}},
    )
    monkeypatch.setattr("modules.pospal_live_data.fetch_live_pospal_data", lambda *_: live)
    monkeypatch.setattr(tools, "_get_window_cache", lambda *_: None)
    monkeypatch.setattr(tools, "_set_window_cache", lambda *_: None)
    monkeypatch.setattr(tools, "_fetch_loss_full_window", lambda *_: pd.DataFrame())
    result = query_product_sales("测试商品", "2026-07")
    assert result["total_revenue"] is None
    assert result["monthly_breakdown"][0]["revenue"] is None
    assert result["metric_quality"] == {"revenue": "source_report_unverified"}
    assert result["order_count"] == 1
    assert result["total_quantity"] == 1.5
