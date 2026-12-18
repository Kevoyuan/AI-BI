from pathlib import Path

import pandas as pd
import pytest

from modules.dashboard_api import DashboardQuery, _build_kpi_deltas


def _daily(revenues, orders):
    return pd.DataFrame({
        "日期": pd.date_range("2026-07-01", periods=len(revenues)).strftime("%Y-%m-%d"),
        "实收金额": revenues,
        "订单笔数": orders,
        "客单价": [revenue / count if count else 0 for revenue, count in zip(revenues, orders)],
        "净利润估算": revenues,
    })


def test_odd_window_compares_equal_calendar_spans():
    daily = _daily([100] * 31, [10] * 31)
    result = _build_kpi_deltas(daily)
    for kpi in ("revenue", "orders", "avgTicket", "netProfit"):
        assert result[kpi] == {"delta": 0.0, "trend": "flat"}
    assert result["comparison"]["baseline"] == {"dateFrom": "2026-07-01", "dateTo": "2026-07-15"}
    assert result["comparison"]["current"] == {"dateFrom": "2026-07-17", "dateTo": "2026-07-31"}


def test_ticket_is_weighted_by_actual_orders_not_sum_of_daily_averages():
    result = _build_kpi_deltas(_daily([100, 100, 100, 100], [1, 100, 10, 10]))
    assert result["avgTicket"]["delta"] == pytest.approx((200 / 20) / (200 / 101) - 1)
    assert result["avgTicket"]["trend"] == "up"


def test_single_day_without_previous_data_is_not_flat():
    daily = _daily([100, 100], [10, 10])
    result = _build_kpi_deltas(daily.iloc[[1]])
    assert result["basis"] == "single_day_no_prev"
    assert result["revenue"] == {"delta": None, "trend": "unknown", "reason": "missing_previous_day"}


def test_zero_base_does_not_invent_one_hundred_percent():
    daily = _daily([0, 100], [0, 10])
    result = _build_kpi_deltas(daily.iloc[[1]], full_daily=daily)
    assert result["revenue"] == {"delta": None, "trend": "unknown", "reason": "zero_baseline"}
    assert result["avgTicket"] == {"delta": None, "trend": "unknown", "reason": "missing_metric"}
    assert result["basisDate"] == "2026-07-01"


def test_multi_day_window_does_not_assume_missing_dates_are_zero():
    daily = _daily([100] * 6, [10] * 6).drop(index=1)
    query = DashboardQuery(2026, 7, "2026-07-01", "2026-07-06")
    result = _build_kpi_deltas(daily, query=query)
    assert result["revenue"] == {"delta": None, "trend": "unknown", "reason": "incomplete_period"}


def test_empty_single_day_has_explicit_unknown():
    query = DashboardQuery(2026, 7, "2026-07-02", "2026-07-02")
    result = _build_kpi_deltas(pd.DataFrame(), query=query)
    assert result["revenue"] == {"delta": None, "trend": "unknown", "reason": "missing_current_day"}


def test_bundled_july_uses_equal_period_order_weighting():
    path = Path(__file__).resolve().parents[1] / "prewarmed_cache/pospal-months/2026-07/sales.parquet"
    sales = pd.read_parquet(path)
    sales["日期"] = pd.to_datetime(sales["销售时间"]).dt.strftime("%Y-%m-%d")
    daily = sales.groupby("日期", as_index=False).agg(实收金额=("实收金额", "sum"), 订单笔数=("流水号", "nunique"))
    daily["客单价"] = daily["实收金额"] / daily["订单笔数"]
    result = _build_kpi_deltas(daily, query=DashboardQuery(2026, 7))
    baseline = sales[sales["日期"] <= "2026-07-15"]
    current = sales[sales["日期"] >= "2026-07-17"]
    baseline_ticket = baseline["实收金额"].sum() / baseline["流水号"].nunique()
    current_ticket = current["实收金额"].sum() / current["流水号"].nunique()
    assert result["avgTicket"]["delta"] == pytest.approx(current_ticket / baseline_ticket - 1)


def test_period_order_counts_match_dashboard_kpi_identity():
    daily = _daily([100, 100, 100, 100], [1, 1, 1, 1])
    sales = pd.DataFrame({"日期": daily["日期"], "流水号": ["A", "A", "B", "C"]})
    result = _build_kpi_deltas(daily, sales=sales)
    assert result["orders"]["delta"] == pytest.approx(1.0)
    assert result["avgTicket"]["delta"] == pytest.approx(-0.5)


def test_month_to_date_ignores_future_and_unfinished_current_day(monkeypatch):
    from datetime import date

    monkeypatch.setattr("modules.dashboard_api.store_today", lambda: date(2026, 7, 5))
    daily = _daily([100, 100, 100, 100, 10], [10, 10, 10, 10, 1])
    result = _build_kpi_deltas(daily, query=DashboardQuery(2026, 7))
    assert result["comparison"]["current"]["dateTo"] == "2026-07-04"
    assert result["revenue"]["delta"] == 0


def test_a_partial_day_is_not_compared_with_a_full_day(monkeypatch):
    from datetime import date

    monkeypatch.setattr("modules.dashboard_api.store_today", lambda: date(2026, 7, 2))
    daily = _daily([100, 10], [10, 1])
    query = DashboardQuery(2026, 7, "2026-07-02", "2026-07-02")
    result = _build_kpi_deltas(daily.iloc[[1]], full_daily=daily, query=query)
    assert result["revenue"] == {"delta": None, "trend": "unknown", "reason": "unclosed_day"}


def test_negative_baseline_profit_improvement_points_up():
    daily = _daily([100, 100], [10, 10])
    daily["净利润估算"] = [-100, -50]
    result = _build_kpi_deltas(daily.iloc[[1]], full_daily=daily)
    assert result["netProfit"] == {"delta": 0.5, "trend": "up"}
