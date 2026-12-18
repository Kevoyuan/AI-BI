from datetime import date

import pandas as pd
import pytest

from modules import ai_assistant as assistant
from modules import analysis_tools as analyses
from modules import dashboard_api, pospal_live_data


@pytest.fixture
def capture_backend(monkeypatch):
    fetched = []

    def fake_dashboard(query, *, force_refresh=False, allow_stale=False):
        fetched.append(("fetch", query))
        return {"meta": {"range": query.label()}}

    def fake_sales(start, end):
        fetched.append(("sales", start, end))
        return pd.DataFrame()

    def fake_archive(year, month):
        fetched.append(("archive", year, month))

    monkeypatch.setattr(dashboard_api, "get_dashboard_payload", fake_dashboard)
    monkeypatch.setattr(analyses, "_fetch_sales_full_window", fake_sales)
    monkeypatch.setattr(pospal_live_data, "archive_month", fake_archive)
    return fetched


@pytest.mark.parametrize(
    "spec",
    [
        "", "not a period", {}, True,
        {"preset": "next_payroll"},
        {"year": 2026}, {"month": 7}, {"year": 2026, "month": False},
        {"date_from": "2026-07-14"},
        {"date_to": "2026-07-15"},
        {"date_from": "2026-07-14", "date_to": None},
        "2026-02-29", "2026-13", "2026-07-15 ~ 2026-07-14",
        {"year": 2026, "month": 8, "date_from": "2026-07-14", "date_to": "2026-07-15"},
        {"preset": "today", "date_from": "2026-07-14", "date_to": "2026-07-15"},
    ],
)
def test_malformed_date_never_invokes_backend_or_archive(spec, capture_backend):
    calls = [
        (assistant.fetch_pospal_data, {"date_spec": spec, "refresh": True, "archive": True}),
        (assistant.run_analysis, {"analysis": "hourly", "date_spec": spec}),
        (assistant.query_product_sales, {"product_name": "吐司", "date_spec": spec}),
    ]
    for tool, kwargs in calls:
        result = tool.invoke(kwargs)
        assert result["ok"] is False
        assert result["code"] == "invalid_date_spec"
        assert result["tool"] == tool.name
        assert "日期范围无效" in result["error"]
    assert capture_backend == []


def test_redundant_year_month_keeps_precise_cross_month_bounds(capture_backend):
    spec = {"year": "2026", "month": "07", "date_from": "2026-07-30", "date_to": "2026-08-03"}
    result = assistant.fetch_pospal_data.invoke({"date_spec": spec})
    assert result["meta"]["range"] == "2026-07-30 → 2026-08-03"
    expect = (date(2026, 7, 30), date(2026, 8, 3))
    assert analyses.resolve_window(spec) == expect
    assistant.query_product_sales.invoke({"product_name": "吐司", "date_spec": spec})
    assistant.run_analysis.invoke({"analysis": "hourly", "date_spec": spec})
    assert capture_backend[1:] == [("sales", *expect), ("sales", *expect)]


@pytest.mark.parametrize(
    "spec, expected",
    [
        ("2024-02-29", (date(2024, 2, 29), date(2024, 2, 29))),
        ("2026年7月", (date(2026, 7, 1), date(2026, 7, 31))),
        ("2026-07 ~ 2026-08", (date(2026, 7, 1), date(2026, 8, 31))),
        ("2026-07-01 → 2026-07-05", (date(2026, 7, 1), date(2026, 7, 5))),
    ],
)
def test_supported_absolute_formats_use_one_calendar(spec, expected):
    query = assistant._parse_date_spec(spec)
    assert analyses.resolve_window(spec) == analyses.resolve_window(query) == expected


def test_store_wall_clock_at_utc_day_boundary(monkeypatch, capture_backend):
    # 16:30 UTC on May 31 is June 1 at the Asia/Shanghai store.
    store_day = date(2026, 6, 1)
    monkeypatch.setattr(pospal_live_data, "store_today", lambda: store_day)
    assert analyses.resolve_window("today") == (store_day, store_day)
    assert analyses.resolve_window("yesterday") == (date(2026, 5, 31),) * 2
    assert analyses.resolve_window("week") == (store_day, date(2026, 6, 7))
    assert analyses.resolve_window("month") == (store_day, store_day)
    assert analyses.resolve_window("last_month") == (date(2026, 5, 1), date(2026, 5, 31))
    for preset in ("today", "yesterday", "week", "month", "last_month"):
        query = assistant._parse_date_spec({"preset": preset})
        assert analyses.resolve_window(query) == analyses.resolve_window(preset)
    assistant.fetch_pospal_data.invoke({"date_spec": "yesterday"})
    assert capture_backend[0][1].label() == "2026-05-31"
    assert capture_backend[0][1].month == 5


def test_omitted_analysis_date_and_null_fetch_have_intentional_defaults(monkeypatch, capture_backend):
    monkeypatch.setattr(pospal_live_data, "store_today", lambda: date(2026, 7, 13))
    assert analyses.resolve_window(None, default_days=60) == (date(2026, 5, 14), date(2026, 7, 13))
    assert assistant.fetch_pospal_data.invoke({"date_spec": None})["meta"]["range"] == "2026-07"
    assistant.run_analysis.invoke({"analysis": "hourly"})
    assistant.query_product_sales.invoke({"product_name": "吐司"})
    assert capture_backend[1:] == [
        ("sales", date(2026, 6, 13), date(2026, 7, 13)),
        ("sales", date(2026, 5, 14), date(2026, 7, 13)),
    ]


def test_constructed_dashboard_query_preserves_bounds_across_calendar_month():
    # DashboardQuery.from_preset can use the current selector month for an exact range.
    query = dashboard_api.DashboardQuery(2026, 8, "2026-07-31", "2026-08-02")
    assert analyses.resolve_window(query) == (date(2026, 7, 31), date(2026, 8, 2))
    assert assistant._parse_date_spec(query).label() == "2026-07-31 → 2026-08-02"
