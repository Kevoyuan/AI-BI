"""Regression tests for the LangGraph AI assistant (L1 insight narrator).

These run inside the project venv that has langgraph + langchain-openai.
On a Python without those deps the whole module is skipped.
"""
import asyncio
import json
import sys
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langchain_openai")

sys.path.insert(0, ".")

from modules import ai_assistant as ai  # noqa: E402


def _patch_llm(monkeypatch, answer_text):
    """Replace the real DeepSeek client with a deterministic fake.

    The fake streams its answer through LangGraph's callback manager so the
    graph's ``stream_mode="messages"`` path (used by ``stream_answer``) is
    genuinely exercised, not just the ainvoke return value.
    """
    from langchain_core.callbacks import CallbackManagerForLLMRun
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, AIMessageChunk
    from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

    class FakeLLM(BaseChatModel):
        @property
        def _llm_type(self):
            return "fake"

        def bind_tools(self, tools, **kwargs):
            # The answer node calls `_build_llm().bind_tools(TOOLS)`; returning
            # self keeps the fake deterministic (no RunnableBinding surprises).
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=answer_text))])

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            for ch in answer_text:
                yield ChatGenerationChunk(message=AIMessageChunk(content=ch), text=ch)

    monkeypatch.setattr(ai, "ChatOpenAI", FakeLLM)


def test_build_context_compresses_payload():
    payload = {
        "meta": {"range": "2026-08", "source": "银豹后台接口"},
        "kpis": {"revenue": 123456, "netProfit": -2000, "netProfitRate": -0.02},
        "alerts": [{"level": "warn", "title": "净利润为负"}],
        "topProducts": [{"name": "可颂", "amount": 12000}],
        "weekdayPattern": [{"weekday": "周二", "revenue": 8000}],
    }
    ctx = ai.build_context_from_payload(payload)
    assert "2026-08" in ctx
    assert "净利润为负" in ctx
    assert "可颂" in ctx
    assert "实收金额=¥123,456.00" in ctx


def test_context_uses_dashboard_kpi_names_and_formats_by_unit():
    from modules.dashboard_api import _build_kpis
    import pandas as pd

    sales = pd.DataFrame({"实收金额": [30.26, 18], "流水号": ["x", "y"]})
    cards = pd.DataFrame({"充值总金额": [96.50]})
    daily = pd.DataFrame({"净利润估算": [3.62]})
    payload = {
        "kpis": _build_kpis(sales, pd.DataFrame(), cards, daily),
        "cumulative": {"实收金额累计": 48.26, "总净利润率": 7.50259},
    }
    ctx = ai.build_context_from_payload(payload)
    assert "实收金额=¥48.26" in ctx
    assert "订单数=2 笔" in ctx
    assert "客单价=¥24.13" in ctx
    assert "充值金额=¥96.50" in ctx
    assert "净利润率(估算)=7.5%" in ctx


def test_context_preserves_zero_canonical_values_and_legacy_ratio():
    ctx = ai.build_context_from_payload({
        "kpis": {
            "orders": 7109, "avgTicket": 0, "ticket": 88,
            "cardRecharge": 0, "recharge": 100, "netProfitRate": -0.02,
        },
    })
    for expected in ("订单数=7,109 笔", "客单价=¥0.00", "充值金额=¥0.00", "净利润率(估算)=-2.0%"):
        assert expected in ctx
    assert "订单数=¥" not in ctx


def test_context_omits_undefined_margin_and_retains_legacy_fields():
    ctx = ai.build_context_from_payload({
        "kpis": {"revenue": 0, "ticket": 12, "recharge": 1.25, "netProfitRate": 0},
        "cumulative": {"实收金额累计": 0, "总净利润率": 0},
    })
    assert "客单价=¥12.00" in ctx
    assert "充值金额=¥1.25" in ctx
    assert "净利润率" not in ctx


def test_context_marks_unavailable_metrics_and_distinguishes_confirmed_zero():
    payload = {
        "kpis": {"revenue": 0, "orders": 0, "avgTicket": 0, "loss": 0, "netProfit": -100},
        "metricQuality": {
            "revenue": {"status": "invalid"}, "orders": {"status": "missing"},
            "avgTicket": {"status": "not_applicable"}, "loss": {"status": "empty"},
        },
    }
    text = ai.build_context_from_payload(payload)
    assert "实收金额=不可用（数据异常）" in text
    assert "订单数=不可用（缺少报表）" in text
    assert "客单价=不可用（不适用）" in text
    assert "报损金额=¥0.00" in text
    assert "净利润(估算)" not in text


def test_context_includes_server_comparison_dates_and_does_not_infer_missing_delta():
    text = ai.build_context_from_payload({
        "kpis": {"revenue": 123, "avgTicket": 41},
        "kpiDeltas": {
            "comparison": {
                "baseline": {"dateFrom": "2026-07-01", "dateTo": "2026-07-15"},
                "current": {"dateFrom": "2026-07-17", "dateTo": "2026-07-31"},
            },
            "revenue": {"delta": 0.125, "trend": "up"},
            "avgTicket": {"delta": None, "trend": "unknown"},
        },
    })
    for expected in ("2026-07-01", "2026-07-15", "2026-07-17", "2026-07-31", "实收金额=+12.50%", "客单价=暂无可比数据"):
        assert expected in text


def test_context_cache_isolates_two_snapshots_of_the_same_range_and_second():
    def payload(snapshot_id, revenue):
        return {
            "meta": {"range": "2026-07", "generatedAt": "2026-08-01 11:00:00", "snapshotId": snapshot_id},
            "kpis": {"revenue": revenue},
        }
    first = ai.build_context_from_payload(payload("snap-a", 100))
    second = ai.build_context_from_payload(payload("snap-b", 200))
    assert "¥100.00" in first
    assert "¥200.00" in second


def test_build_context_handles_empty():
    assert "暂无" in ai.build_context_from_payload(None)


def test_system_prompt_includes_domain_knowledge():
    prompt = ai._build_system_prompt("## 当前时间范围：2026-08")
    assert "经营领域知识" in prompt
    assert "报废率" in prompt and "试吃" in prompt  # distilled from skills
    assert "2026-08" in prompt  # context snapshot still embedded


def test_graph_orchestration_returns_answer(monkeypatch):
    _patch_llm(monkeypatch, "这是一段测试回答。")
    from langchain_core.messages import HumanMessage

    async def run():
        graph = ai.get_graph()
        return await graph.ainvoke(
            {
                "messages": [HumanMessage(content="这家店有什么问题？")],
                "context": "## 当前时间范围：2026-08",
                "question": "这家店有什么问题？",
            }
        )

    result = asyncio.run(run())
    assert result["messages"][-1].content == "这是一段测试回答。"


def test_stream_answer_yields_tokens(monkeypatch):
    _patch_llm(monkeypatch, "逐字回答")

    async def run():
        items = []
        async for t in ai.stream_answer("hi", "ctx", []):
            items.append(t)
        return items

    items = asyncio.run(run())
    # stream_answer now yields {"token": ...} / {"status": ...} dicts for SSE
    assert "".join(i.get("token", "") for i in items) == "逐字回答"


def test_deepseek_flash_cost_uses_beijing_off_peak_rates():
    usage = {
        "model": "deepseek-v4-flash",
        "inputTokens": 1_000,
        "cacheHitTokens": 400,
        "cacheMissTokens": 600,
        "outputTokens": 200,
    }
    # 00:00 UTC = 08:00 Beijing, which is off-peak.
    result = ai._build_usage_summary([usage], datetime(2026, 8, 28, tzinfo=timezone.utc))
    expected = (400 * 0.05 + 600 * 1.5 + 200 * 4.5) / 1_000_000
    assert result["pricingPeriod"] == "off_peak"
    assert result["estimatedCostCny"] == pytest.approx(expected)
    assert result["modelVersion"] == "DeepSeek-V4-Flash-0731"


def test_deepseek_flash_cost_uses_beijing_peak_rates():
    usage = {
        "model": "deepseek-v4-flash",
        "inputTokens": 1_000,
        "cacheHitTokens": 400,
        "cacheMissTokens": 600,
        "outputTokens": 200,
    }
    # 02:00 UTC = 10:00 Beijing, which is peak.
    result = ai._build_usage_summary([usage], datetime(2026, 8, 28, 2, tzinfo=timezone.utc))
    expected = (400 * 0.10 + 600 * 3.0 + 200 * 9.0) / 1_000_000
    assert result["pricingPeriod"] == "peak"
    assert result["estimatedCostCny"] == pytest.approx(expected)


def test_extract_chunk_usage_includes_cache_hits(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
    chunk = SimpleNamespace(
        usage_metadata={
            "input_tokens": 87,
            "output_tokens": 26,
            "total_tokens": 113,
            "input_token_details": {"cache_read": 32},
        },
        response_metadata={"model_name": "deepseek-v4-flash"},
    )
    result = ai._extract_chunk_usage(chunk)
    assert result == {
        "inputTokens": 87,
        "cacheHitTokens": 32,
        "cacheMissTokens": 55,
        "outputTokens": 26,
        "totalTokens": 113,
        "model": "deepseek-v4-flash",
    }


def test_stream_answer_does_not_duplicate_explicit_history_with_checkpointer(monkeypatch):
    """Browser-supplied history must select the stateless graph path."""
    _patch_llm(monkeypatch, "历史回答")
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None

    async def run():
        items = []
        async for item in ai.stream_answer(
            "第二问",
            "ctx",
            [{"role": "user", "content": "第一问"}, {"role": "assistant", "content": "第一答"}],
            thread_id="browser-session",
        ):
            items.append(item)
        return items

    items = asyncio.run(run())
    assert "".join(item.get("token", "") for item in items) == "历史回答"
    assert ai._STATEFUL_GRAPH is None


def test_trim_payload_scopes():
    full = {
        "meta": {"range": "2026-08"},
        "kpis": {"revenue": 1},
        "daily": [{"日期": "2026-08-01", "实收金额": 100}] * 5,
        "raw": {"rows": [{"流水号": "A"}]},
        "unusedKey": 123,
    }
    s = ai._trim_payload(full, "summary")
    assert "kpis" in s and "unusedKey" not in s
    r = ai._trim_payload(full, "raw")
    assert r["raw"]["rows"] == [{"流水号": "A"}]
    assert ai._trim_payload(full, "full") is full

    # digest: pre-compressed TEXT snapshot (token-minimal)
    d = ai._trim_payload(full, "digest")
    assert isinstance(d.get("digest"), str) and "2026-08" in d["digest"]
    assert "daily" not in d  # no raw arrays in digest

    # chart: capped arrays, no huge sections
    c = ai._trim_payload(full, "chart")
    assert len(c["daily"]) == 5  # capped by limit
    big = {"meta": {}, "daily": list(range(200)), "weatherDaily": list(range(50))}
    c2 = ai._trim_payload(big, "chart")
    assert len(c2["daily"]) <= 60 and "weatherDaily" not in c2


def test_fetch_pospal_data_parses_date_spec(monkeypatch):
    """Tool 的 date_spec 解析 + scope 裁剪（不碰真实银豹网络）。"""
    import modules.dashboard_api as da

    captured = {}

    def fake_get(query, *, force_refresh=False, allow_stale=False):
        captured["query"] = query
        captured["refresh"] = force_refresh
        captured["allow_stale"] = allow_stale
        return {"meta": {"range": query.label()}, "kpis": {"revenue": 9}, "daily": []}

    monkeypatch.setattr(da, "get_dashboard_payload", fake_get)

    # ToolNode calls tools via .invoke(args_dict); default scope = digest (text)
    result = ai.fetch_pospal_data.invoke({"date_spec": {"preset": "week"}})
    assert captured["query"].date_from and captured["query"].date_to
    assert captured["refresh"] is False
    assert captured["allow_stale"] is True
    assert isinstance(result["digest"], str)  # token-minimal text by default

    # chart scope returns capped arrays for drawing
    chart = ai.fetch_pospal_data.invoke(
        {"date_spec": {"year": 2026, "month": 3}, "scope": "chart"}
    )
    assert "daily" in chart and "kpis" in chart

    ai.fetch_pospal_data.invoke(
        {"date_spec": {"year": 2026, "month": 3}, "refresh": True}
    )
    assert (captured["query"].year, captured["query"].month) == (2026, 3)
    assert captured["refresh"] is True
    assert captured["allow_stale"] is False

    # date range must also carry year/month (DashboardQuery requires them)
    ai.fetch_pospal_data.invoke(
        {"date_spec": {"date_from": "2026-03-01", "date_to": "2026-03-07"}}
    )
    assert captured["query"].date_from == "2026-03-01"
    assert captured["query"].date_to == "2026-03-07"
    assert (captured["query"].year, captured["query"].month) == (2026, 3)


def test_fetch_tool_archive_flag(monkeypatch):
    """archive=True 应把涉及的月份交给 pospal_live_data.archive_month。"""
    import modules.dashboard_api as da
    import modules.pospal_live_data as pl

    monkeypatch.setattr(
        da,
        "get_dashboard_payload",
        lambda q, *, force_refresh=False, allow_stale=False: {
            "meta": {},
            "kpis": {},
        },
    )
    archived = []
    monkeypatch.setattr(pl, "archive_month", lambda y, m: archived.append((y, m)) or True)

    ai.fetch_pospal_data.invoke(
        {"date_spec": {"year": 2026, "month": 3}, "archive": True}
    )
    assert (2026, 3) in archived

    # 跨月日期区间 → 覆盖两个月份
    ai.fetch_pospal_data.invoke(
        {
            "date_spec": {"date_from": "2026-02-25", "date_to": "2026-03-05"},
            "archive": True,
        }
    )
    assert (2026, 2) in archived and (2026, 3) in archived


def test_run_analysis_dispatch(monkeypatch):
    """run_analysis 按 analysis 分发到 forecast / weather。"""
    import modules.analysis_tools as at

    called = {}
    monkeypatch.setattr(
        at,
        "run_forecast",
        lambda ds, horizon: called.update({"kind": "forecast", "h": horizon}) or {"ok": 1},
    )
    monkeypatch.setattr(
        at, "run_weather_impact", lambda ds: called.update({"kind": "weather"}) or {"ok": 1}
    )

    ai.run_analysis.invoke(
        {"analysis": "forecast", "date_spec": {"preset": "month"}, "horizon": "tomorrow"}
    )
    assert called["kind"] == "forecast" and called["h"] == "tomorrow"

    ai.run_analysis.invoke({"analysis": "weather"})
    assert called["kind"] == "weather"

    with pytest.raises(ValueError):
        ai.run_analysis.invoke({"analysis": "bogus", "date_spec": {}})


def test_resolve_window_formats():
    """验证 resolve_window 对字符串、字典及 DashboardQuery 的解析能力。"""
    from datetime import date
    import modules.analysis_tools as at
    from modules.dashboard_api import DashboardQuery

    # 1. 字符串预设按门店时区
    from modules.pospal_live_data import store_today

    s, e = at.resolve_window("today")
    assert s == e == store_today()

    # 2. 字符串具体日期
    s, e = at.resolve_window("2026-08-22")
    assert s == e == date(2026, 8, 22)

    # 3. 字符串区间
    s, e = at.resolve_window("2026-08-01 ~ 2026-08-22")
    assert s == date(2026, 8, 1) and e == date(2026, 8, 22)

    # 4. DashboardQuery 对象
    dq = DashboardQuery(year=2026, month=8, date_from="2026-08-22", date_to="2026-08-22")
    s, e = at.resolve_window(dq)
    assert s == e == date(2026, 8, 22)


def test_weather_impact_attribution(monkeypatch):
    """验证 run_weather_impact 能够提取目标日实况并给出量化归因。"""
    import modules.analysis_tools as at
    import pandas as pd

    # Mock 销售数据与天气数据
    mock_sales = pd.DataFrame([
        {"日期": "2026-08-01", "实收金额": 9000},
        {"日期": "2026-08-08", "实收金额": 6500},
        {"日期": "2026-08-15", "实收金额": 7200},
        {"日期": "2026-08-22", "实收金额": 5400},
    ])
    mock_weather = pd.DataFrame([
        {"日期": "2026-08-01", "天气": "晴", "最高温": 34, "最低温": 27, "降水量mm": 0},
        {"日期": "2026-08-08", "天气": "多云", "最高温": 32, "最低温": 26, "降水量mm": 0},
        {"日期": "2026-08-15", "天气": "晴", "最高温": 33, "最低温": 27, "降水量mm": 0},
        {"日期": "2026-08-22", "天气": "暴雨", "最高温": 28, "最低温": 24, "降水量mm": 45},
    ])

    monkeypatch.setattr(at, "_fetch_sales_window", lambda s, e: mock_sales)
    monkeypatch.setattr(at, "_fetch_weather_window", lambda s, e: mock_weather)

    res = at.run_weather_impact("2026-08-22")
    assert res["analysis"] == "weather"
    assert "目标日天气实况" in res and len(res["目标日天气实况"]) > 0
    assert res["目标日天气实况"][-1]["天气"] == "暴雨"
    assert "天气归因诊断" in res
    assert "暴雨" in res["天气归因诊断"]


def test_forecast_tomorrow_anchor_date(monkeypatch):
    """验证 run_forecast 可以根据基准日期准确预测次日。"""
    import modules.analysis_tools as at
    import pandas as pd

    # 构造历史 4 个周日 (2026-08-02, 08-09, 08-16, 08-23)
    mock_sales = pd.DataFrame([
        {"日期": "2026-08-02", "实收金额": 14000}, # 周日
        {"日期": "2026-08-09", "实收金额": 11000}, # 周日
        {"日期": "2026-08-16", "实收金额": 12000}, # 周日
        {"日期": "2026-08-22", "实收金额": 5400},  # 周六（基准日）
    ])
    monkeypatch.setattr(at, "_fetch_sales_window", lambda s, e: mock_sales)

    res = at.run_forecast("2026-08-22", horizon="tomorrow")
    assert res["analysis"] == "forecast"
    assert res["基准日期"] == "2026-08-22"
    pred = res["result"]
    assert pred["预测目标日期"] == "2026-08-23"
    assert pred["目标星期"] == "周日"
    assert pred["预测明天销售额"] > 10000


def test_default_model_is_deepseek_flash(monkeypatch):
    """验证未配置环境变量时默认模型为 deepseek-flash。"""
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    assert ai._configured_model() == "deepseek-flash"
    cfg = ai.get_ai_cost_config()
    assert cfg["model"] == "deepseek-flash"
    assert cfg["modelVersion"] == "DeepSeek-Flash"
    assert cfg["pricesCnyPerMillion"] is not None


def test_deepseek_flash_pricing_calculation():
    """验证 deepseek-flash 官方定价高峰与闲时计算精度。"""
    usage = {
        "model": "deepseek-flash",
        "inputTokens": 2_000,
        "cacheHitTokens": 1_000,
        "cacheMissTokens": 1_000,
        "outputTokens": 500,
    }
    # 00:00 UTC = 08:00 Beijing (off_peak)
    off_peak_res = ai._build_usage_summary([usage], datetime(2026, 8, 28, 0, tzinfo=timezone.utc))
    assert off_peak_res["pricingPeriod"] == "off_peak"
    assert off_peak_res["modelVersion"] == "DeepSeek-Flash"
    # off_peak: hit 0.05, miss 1.5, out 4.5
    expected_off_peak = (1000 * 0.05 + 1000 * 1.5 + 500 * 4.5) / 1_000_000
    assert off_peak_res["estimatedCostCny"] == pytest.approx(expected_off_peak)

    # 02:00 UTC = 10:00 Beijing (peak)
    peak_res = ai._build_usage_summary([usage], datetime(2026, 8, 28, 2, tzinfo=timezone.utc))
    assert peak_res["pricingPeriod"] == "peak"
    # peak: hit 0.10, miss 3.0, out 9.0
    expected_peak = (1000 * 0.10 + 1000 * 3.0 + 500 * 9.0) / 1_000_000
    assert peak_res["estimatedCostCny"] == pytest.approx(expected_peak)


def test_llm_client_caching_and_reuse(monkeypatch):
    """验证 _get_bound_llm 对 LLM 客户端的单例缓存复用。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-flash")
    ai.clear_llm_cache()

    bound1 = ai._get_bound_llm()
    bound2 = ai._get_bound_llm()
    assert bound1 is bound2

    # 重置缓存后重新创建
    ai.clear_llm_cache()
    bound3 = ai._get_bound_llm()
    assert bound3 is not bound1


def test_context_cache_and_invalidation():
    """验证相同 range 与 generatedAt 的 context 快速缓存与清理。"""
    ai.clear_context_cache()
    payload = {
        "meta": {"range": "2026-08", "generatedAt": "2026-08-28T12:00:00", "source": "测试数据"},
        "kpis": {"revenue": 88888},
    }
    ctx1 = ai.build_context_from_payload(payload)
    ctx2 = ai.build_context_from_payload(payload)
    assert ctx1 == ctx2
    assert (payload["meta"]["range"], payload["meta"]["generatedAt"]) in ai._CONTEXT_CACHE
    ai.clear_context_cache()
    assert len(ai._CONTEXT_CACHE) == 0


def test_analysis_tools_window_micro_cache(monkeypatch):
    """验证 analysis_tools 数据窗口微缓存复用。"""
    import modules.analysis_tools as at
    from datetime import date
    import pandas as pd

    at.clear_analysis_cache()
    call_count = 0

    def mock_fetch(y, m):
        nonlocal call_count
        call_count += 1
        from types import SimpleNamespace
        return SimpleNamespace(
            sales=pd.DataFrame([{"销售时间": "2026-08-01 10:00:00", "实收金额": 500}]),
            loss=pd.DataFrame(),
            cards=pd.DataFrame(),
            cards_detail=pd.DataFrame(),
            sales_detail=pd.DataFrame(),
            payments=pd.DataFrame(),
        )

    import modules.pospal_live_data as pld
    monkeypatch.setattr(pld, "fetch_live_pospal_data", mock_fetch)

    # 第一次查询应调用 mock_fetch
    d_start, d_end = date(2026, 8, 1), date(2026, 8, 2)
    df1 = at._fetch_sales_window(d_start, d_end)
    assert call_count == 1
    assert not df1.empty

    # 第二次查询命中缓存，不增加 call_count
    df2 = at._fetch_sales_window(d_start, d_end)
    assert call_count == 1
    assert len(df1) == len(df2)

    at.clear_analysis_cache()


# --------------------------------------------------------------------------- #
# Bounded tool execution + graph step cap
# --------------------------------------------------------------------------- #
def _tool_call_llm(monkeypatch, *, rounds: int, final_text: str = "分析完成"):
    """FakeLLM that asks for one tool then answers (or loops ``rounds`` times)."""
    from langchain_core.callbacks import CallbackManagerForLLMRun
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, AIMessageChunk
    from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

    state = {"calls": 0}

    class ToolCallLLM(BaseChatModel):
        @property
        def _llm_type(self):
            return "tool-call-fake"

        def bind_tools(self, tools, **kwargs):
            return self

        def _next_message(self):
            state["calls"] += 1
            if state["calls"] <= rounds:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "run_analysis",
                            "args": {"analysis": "weather", "date_spec": {"preset": "month"}},
                            "id": f"call_{state['calls']}",
                        }
                    ],
                )
            return AIMessage(content=final_text)

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            return ChatResult(generations=[ChatGeneration(message=self._next_message())])

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            # stream_mode="messages" drives this path, so tool calls have to be
            # emitted as chunks too — otherwise the loop test never loops.
            message = self._next_message()
            if message.tool_calls:
                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content="",
                        tool_call_chunks=[
                            {
                                "name": call["name"],
                                "args": json.dumps(call["args"]),
                                "id": call["id"],
                                "index": index,
                            }
                            for index, call in enumerate(message.tool_calls)
                        ],
                    )
                )
            else:
                yield ChatGenerationChunk(
                    message=AIMessageChunk(content=message.content), text=message.content
                )

    monkeypatch.setattr(ai, "ChatOpenAI", ToolCallLLM)
    return state


def _stub_weather(monkeypatch, calls=None):
    import modules.analysis_tools as at

    def fake(date_spec):
        if calls is not None:
            calls.append(date_spec)
        return {"analysis": "weather", "ok": True}

    monkeypatch.setattr(at, "run_weather_impact", fake)


def test_graph_runs_one_real_tool_round(monkeypatch):
    """answer -> tools -> answer must actually execute a bounded tool."""
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None
    _tool_call_llm(monkeypatch, rounds=1)
    seen = []
    _stub_weather(monkeypatch, seen)

    from langchain_core.messages import HumanMessage

    async def run():
        return await ai.get_graph().ainvoke(
            {
                "messages": [HumanMessage(content="天气影响大吗")],
                "context": "ctx",
                "question": "天气影响大吗",
            }
        )

    result = asyncio.run(run())
    assert seen, "ToolNode did not execute run_analysis"
    assert result["messages"][-1].content == "分析完成"
    # The tool result is in the transcript, so the answer was really grounded.
    tool_messages = [m for m in result["messages"] if m.__class__.__name__ == "ToolMessage"]
    assert tool_messages and "weather" in tool_messages[0].content
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None


def test_bounded_tool_returns_timeout_as_data_and_keeps_schema(monkeypatch):
    from langchain_core.tools import tool as lc_tool

    @lc_tool
    def slow_probe(product_name: str, limit: int = 3) -> dict:
        """慢工具。"""
        time.sleep(0.5)
        return {"ok": True}

    monkeypatch.setattr(ai, "TOOL_TIMEOUT_SECONDS", 0.05)
    bounded = ai._bounded(slow_probe)

    # Schema and name survive the wrapper, so bind_tools emits the same JSON.
    assert bounded.name == slow_probe.name
    assert (
        bounded.tool_call_schema.model_json_schema()
        == slow_probe.tool_call_schema.model_json_schema()
    )

    # A deadline is reported to the model, not raised: raising inside ToolNode
    # aborts the answer instead of letting the model explain the failure.
    result = asyncio.run(bounded.ainvoke({"product_name": "生吐司"}))
    assert result["ok"] is False
    assert "超过" in result["error"]
    # The sync path is intentionally unbounded so direct callers/tests are simple.
    assert bounded.invoke({"product_name": "生吐司"}) == {"ok": True}


def test_bounded_tool_turns_exceptions_into_data(monkeypatch):
    from langchain_core.tools import tool as lc_tool

    @lc_tool
    def broken_probe(product_name: str) -> dict:
        """会抛异常的工具。"""
        raise ValueError("坏参数")

    bounded = ai._bounded(broken_probe)
    result = asyncio.run(bounded.ainvoke({"product_name": "生吐司"}))
    assert result["ok"] is False
    assert "坏参数" in result["error"]


def test_tool_slots_reject_instead_of_queueing(monkeypatch):
    monkeypatch.setattr(ai, "_TOOL_SLOTS", threading.BoundedSemaphore(1))
    monkeypatch.setattr(ai, "_TOOL_QUEUE_WAIT_SECONDS", 0.01)
    held = ai._TOOL_SLOTS.acquire()  # occupy the only slot
    try:
        assert held
        with pytest.raises(ai.ToolBusyError):
            ai._execute_guarded(lambda **_: {"ok": True}, {})
    finally:
        ai._TOOL_SLOTS.release()


def test_graph_stops_at_step_cap_with_actionable_error(monkeypatch):
    """A model that keeps calling tools must stop, and say why."""
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None
    _tool_call_llm(monkeypatch, rounds=99)
    _stub_weather(monkeypatch)
    monkeypatch.setattr(ai, "MAX_GRAPH_STEPS", 4)

    async def run():
        return [item async for item in ai.stream_answer("一直查", "ctx", [])]

    items = asyncio.run(run())
    errors = [item["error"] for item in items if item.get("error")]
    assert errors, items
    assert "拆成更具体" in errors[0]
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None


def test_max_output_tokens_is_configurable(monkeypatch):
    monkeypatch.delenv("AI_MAX_OUTPUT_TOKENS", raising=False)
    assert ai._max_output_tokens() == 4096

    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "6000")
    assert ai._max_output_tokens() == 6000

    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "not-a-number")
    assert ai._max_output_tokens() == 4096

    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "10")
    assert ai._max_output_tokens() == 256  # floor, never a 10-token answer


def test_llm_client_picks_up_new_output_cap(monkeypatch):
    """The cache key must include max_tokens, or an env change is ignored."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "2048")
    ai.clear_llm_cache()
    assert ai._build_llm().max_tokens == 2048

    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "5000")
    assert ai._build_llm().max_tokens == 5000
    ai.clear_llm_cache()


def test_tool_timeout_becomes_a_tool_message(monkeypatch):
    """A slow tool must not abort the answer: the model gets an error it can explain."""
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None
    _tool_call_llm(monkeypatch, rounds=1)
    monkeypatch.setattr(ai, "TOOL_TIMEOUT_SECONDS", 0.05)

    import modules.analysis_tools as at

    def slow_weather(date_spec):
        time.sleep(0.4)
        return {"analysis": "weather"}

    monkeypatch.setattr(at, "run_weather_impact", slow_weather)

    from langchain_core.messages import HumanMessage

    async def run():
        return await ai.get_graph().ainvoke(
            {
                "messages": [HumanMessage(content="天气影响大吗")],
                "context": "ctx",
                "question": "天气影响大吗",
            }
        )

    result = asyncio.run(run())
    tool_messages = [m for m in result["messages"] if m.__class__.__name__ == "ToolMessage"]
    assert tool_messages, "the tool failure disappeared instead of reaching the model"
    assert "超过" in tool_messages[0].content or "ToolTimeout" in tool_messages[0].content
    # The graph still produced a final answer instead of raising.
    assert result["messages"][-1].content == "分析完成"
    ai._GRAPH = None
    ai._STATEFUL_GRAPH = None


def test_sample_stream_does_not_report_false_live_tool_activity(monkeypatch):
    monkeypatch.setattr(ai, "_GRAPH", None)
    model = _tool_call_llm(monkeypatch, rounds=1, final_text="当前脱敏样本没有天气证据。")
    seen = []
    _stub_weather(monkeypatch, seen)

    async def run():
        return [
            item async for item in ai.stream_answer(
                "这周天气如何？", "脱敏样本 2026-07", sample_only=True,
            )
        ]

    events = asyncio.run(run())
    assert model["calls"] == 2  # fake requested a tool and received the scope error
    assert seen == []
    assert not any(event.get("status") == "tool" or event.get("error") for event in events)
    assert "".join(event.get("token", "") for event in events) == "当前脱敏样本没有天气证据。"
