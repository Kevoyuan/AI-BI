"""Contract tests for the rendered AI summary, without making model calls."""

from modules.ai_assistant import build_context_from_payload
from modules.dashboard_snapshots import SnapshotLedger
from modules.demo_dashboard import get_sample_dashboard


def test_public_july_snapshot_prints_real_product_category_and_weekday_fields():
    ledger = SnapshotLedger()
    payload = ledger.read(ledger.remember(get_sample_dashboard()))
    context = build_context_from_payload(payload)

    assert "经典原味挞（实收金额=¥9,080.60，销售数量=2,040 件，订单数=651 笔）" in context
    assert "按实收金额降序，不是销量排名" in context
    assert "现烤（实收金额=¥161,090.57，毛利率代理=0.0%）" in context
    assert "不能用来比较分类盈利" in context
    assert "2026-07-01 周三（实收金额=¥4,062.28，订单数=152 笔）" in context
    assert "不是全期按星期汇总" in context
    assert "弯曲腊烛（实收金额=¥6.00，销售数量=2 件，订单数=2 笔）" in context
    assert "按实收金额升序，不是销量排名" in context
    assert "None" not in context


def test_legacy_aliases_and_explicit_units_do_not_override_canonical_fields():
    payload = {
        "topProducts": [
            {"name": "销量多", "amount": 30, "quantity": 63, "orders": 13},
            {"name": "金额高", "amount": 55.25, "quantity": 2.5, "orders": 2},
            {"商品名称": "官方字段", "name": "旧名", "实收金额": 0, "amount": 99,
             "销售数量": 0, "quantity": 100, "订单数": 0, "orders": 50},
        ],
        "categoryMargin": [{"category": "面包", "revenue": 0, "margin": 0}],
        "weekdayPattern": [{"weekday": "周二", "revenue": 100, "orders": 0}],
        "slowMovers": [{"name": "退货", "amount": -15, "quantity": -1, "orders": 1}],
    }
    context = build_context_from_payload(payload)
    assert context.index("金额高（") < context.index("销量多（")
    assert "金额高（实收金额=¥55.25，销售数量=2.5 件，订单数=2 笔）" in context
    assert "官方字段（实收金额=¥0.00，销售数量=0 件，订单数=0 笔）" in context
    assert "旧名" not in context
    assert "面包（实收金额=¥0.00，毛利率代理=0.0%）" in context
    assert "周二（实收金额=¥100.00，订单数=0 笔）" in context
    assert "未提供具体日期" in context
    assert "退货（实收金额=¥-15.00，销售数量=-1 件，订单数=1 笔）" in context


def test_missing_or_malformed_rows_do_not_render_invented_names_or_data():
    rows = [None, "junk", {}, {"商品名称": None, "实收金额": 2},
            {"商品名称": "不可核验", "实收金额": None, "amount": 100},
            {"商品名称": "坏金额", "实收金额": "NaN"},
            {"商品名称": "布尔值", "实收金额": True}]
    context = build_context_from_payload({
        "topProducts": rows, "slowMovers": rows,
        "categoryMargin": [{"收入分类": "", "毛利率": 0}, {"收入分类": "空", "毛利率": None}],
        "weekdayPattern": [{"周几": 9, "实收金额": 10}, {"日期": "2026-07-99", "实收金额": 1}],
    })
    assert context == ""


def test_invalid_revenue_suppresses_summary_sections():
    context = build_context_from_payload({
        "metricQuality": {"revenue": {"status": "invalid"}},
        "topProducts": [{"商品名称": "不可信商品", "实收金额": 5}],
        "categoryMargin": [{"收入分类": "不可信分类", "毛利率": 0}],
        "weekdayPattern": [{"周几": 3, "日期": "2026-07-02", "实收金额": 5}],
        "slowMovers": [{"商品名称": "不可信滞销", "实收金额": 5}],
    })
    assert "实收金额=不可用" in context
    assert "不可信" not in context
    assert "2026-07-02" not in context
