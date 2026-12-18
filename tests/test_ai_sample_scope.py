"""Public sample chat stays on its pinned summary, even on model tool retries."""
import asyncio
import json
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from modules import ai_assistant as assistant


def test_sample_graph_denies_all_live_tools_before_dispatch(monkeypatch):
    attempted_backend = []

    def forbidden(*args, **kwargs):
        attempted_backend.append((args, kwargs))
        raise AssertionError("sample requested live data")

    monkeypatch.setattr("modules.dashboard_api.get_dashboard_payload", forbidden)
    monkeypatch.setattr("modules.pospal_live_data.fetch_live_pospal_data", forbidden)
    monkeypatch.setattr("modules.pospal_live_data.archive_month", forbidden)
    monkeypatch.setattr("modules.analysis_tools.run_weather_impact", forbidden)
    monkeypatch.setattr("modules.analysis_tools.query_product_sales", forbidden)

    calls = [
        {"id": "inside", "name": "fetch_pospal_data", "args": {"date_spec": "2026-07"}},
        {"id": "outside", "name": "fetch_pospal_data",
         "args": {"date_spec": "2026-06", "refresh": True, "archive": True}},
        {"id": "weather", "name": "run_analysis", "args": {"analysis": "weather"}},
        {"id": "product", "name": "query_product_sales", "args": {"product_name": "吐司"}},
    ]
    seen = []

    async def fake_model(messages):
        seen.append(messages)
        if len(seen) == 1:
            return AIMessage(content="", tool_calls=calls)
        if len(seen) == 2:
            return AIMessage(content="", tool_calls=[
                {"id": "retry", "name": "run_analysis",
                 "args": {"analysis": "hourly", "date_spec": "2026-07"}},
            ])
        return AIMessage(content="当前脱敏样本没有这些明细。")

    monkeypatch.setattr(assistant, "_get_bound_llm", lambda: SimpleNamespace(ainvoke=fake_model))
    context = "## 当前时间范围：2026-07（数据来源：脱敏样本）"
    result = asyncio.run(assistant._build_graph().ainvoke({
        "messages": [HumanMessage(content="查六月天气和吐司详情")],
        "context": context,
        "question": "查六月天气和吐司详情",
        "sample_only": True,
    }))
    assert attempted_backend == []
    replies = [item for item in result["messages"] if isinstance(item, ToolMessage)]
    assert {item.tool_call_id for item in replies} == {item["id"] for item in calls} | {"retry"}
    for item in replies:
        data = json.loads(item.content)
        assert data["code"] == "sample_scope_only"
        assert data["sourceKind"] == "bundled_sample"
        assert data["ok"] is False
    assert "只根据当前这份脱敏样本" in seen[0][0].content
    assert context in seen[0][0].content


def test_sample_policy_does_not_carry_over_to_a_live_graph_turn(monkeypatch):
    from langgraph.checkpoint.memory import MemorySaver

    fetched = []

    def fake_weather(spec):
        fetched.append(spec)
        return {"analysis": "weather", "result": "live"}

    async def fake_model(messages):
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content="工具已回复")
        call_id = f"tool-{len(messages)}"
        return AIMessage(content="", tool_calls=[
            {"id": call_id, "name": "run_analysis", "args": {"analysis": "weather", "date_spec": "2026-07"}},
        ])

    monkeypatch.setattr("modules.analysis_tools.run_weather_impact", fake_weather)
    monkeypatch.setattr(assistant, "_get_bound_llm", lambda: SimpleNamespace(ainvoke=fake_model))
    graph = assistant._build_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "scope-regression"}}

    async def run():
        for sample_only in (True, False, True):
            answer = await graph.ainvoke({
                "messages": [HumanMessage(content="请查询")],
                "context": "当前看板",
                "question": "请查询",
                "sample_only": sample_only,
            }, config=config)
            result = [item for item in answer["messages"] if isinstance(item, ToolMessage)][-1]
            data = json.loads(result.content)
            assert (data.get("code") == "sample_scope_only") is sample_only

    asyncio.run(run())
    assert fetched == ["2026-07"]
