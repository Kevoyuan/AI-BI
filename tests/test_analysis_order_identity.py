"""One order identity policy for Dashboard, product lookup, and basket tools."""
from datetime import date

import pandas as pd
import pytest

from modules import analysis_tools
from modules.dashboard_api import DashboardQuery, _concat_live_data, build_dashboard_payload
from modules.pospal_live_data import LivePospalData, load_bundled_sample

JUNE_JULY = {"date_from": "2026-06-01", "date_to": "2026-07-31"}


@pytest.fixture(autouse=True)
def reset_analysis_cache():
    analysis_tools.clear_analysis_cache()
    yield
    analysis_tools.clear_analysis_cache()


def test_bundled_cross_month_ai_orders_match_dashboard(monkeypatch):
    june, july = [load_bundled_sample(2026, m) for m in (6, 7)]
    months = {6: june, 7: july}
    monkeypatch.setattr("modules.pospal_live_data.fetch_live_pospal_data", lambda y, m: months[m])

    query = DashboardQuery(2026, 6, **JUNE_JULY)
    dashboard = build_dashboard_payload(_concat_live_data([june, july]), query)
    full_sales = analysis_tools._fetch_sales_full_window(date(2026, 6, 1), date(2026, 7, 31))
    assert dashboard["kpis"]["orders"] == full_sales["流水号"].nunique() == 11_421
    assert analysis_tools.run_basket_analysis(JUNE_JULY)["total_transactions"] == 11_421

    june_only = analysis_tools._fetch_sales_full_window(date(2026, 6, 1), date(2026, 6, 30))
    assert set(june_only["流水号"]) == set(june.sales["流水号"])


def test_no_false_basket_pairs_and_product_orders_are_deduplicated(monkeypatch):
    def make(month, rows):
        when = pd.Timestamp(f"2026-{month:02d}-10 14:00")
        sales = pd.DataFrame([
            {"流水号": label, "商品名称": name, "销售时间": when,
             "销售数量": 1, "实收金额": 15, "商品条码": name}
            for label, name in rows
        ])
        return LivePospalData(sales, *(pd.DataFrame() for _ in range(4)), order_namespace=f"TXN-2026-{month:02d}")

    # Common appears twice in each month, but once per ticket. Reusing the
    # local ticket label must not fuse JuneOnly and JulyOnly into one ticket.
    months = {
        month: make(month, [(f"TXN-{i:04d}", name)
                            for i in range(1, 4)
                            for name in ("Common", "Common", unique)])
        for month, unique in ((6, "JuneOnly"), (7, "JulyOnly"))
    }
    monkeypatch.setattr("modules.pospal_live_data.fetch_live_pospal_data", lambda y, m: months[m])
    result = analysis_tools.query_product_sales("Common", JUNE_JULY)
    assert result["order_count"] == 6
    basket = analysis_tools.run_basket_analysis(JUNE_JULY)
    assert basket["total_transactions"] == 6
    assert {frozenset((pair["item_a"], pair["item_b"])) for pair in basket["top_pairs"]} == {
        frozenset(("Common", "JuneOnly")), frozenset(("Common", "JulyOnly")),
    }



def test_namespace_does_not_change_raw_ids_or_make_missing_tickets():
    from modules.order_identity import scope_order_ids
    source = pd.DataFrame({"流水号": ["TXN-0001", "TXN-2026-06:TXN-0002", "", "  ", None, pd.NA]})
    snapshot = source.copy(deep=True)
    namespaced = scope_order_ids(source, "TXN-2026-06", multi_month=True)
    assert namespaced["流水号"].iloc[:2].tolist() == ["TXN-2026-06:TXN-0001", "TXN-2026-06:TXN-0002"]
    assert namespaced["流水号"].iloc[2:].isna().all()
    pd.testing.assert_frame_equal(scope_order_ids(namespaced, "TXN-2026-06", multi_month=True), namespaced)
    pd.testing.assert_frame_equal(source, snapshot)
    raw = pd.DataFrame({"流水号": [9007199254740993, "0002", pd.NA]})
    pd.testing.assert_frame_equal(scope_order_ids(raw, None, multi_month=True), raw)
    no_id = pd.DataFrame({"quantity": [1]})
    pd.testing.assert_frame_equal(scope_order_ids(no_id, "TXN-2026-06", multi_month=True), no_id)
