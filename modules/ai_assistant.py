"""LangGraph-based AI assistant for the AI-BI Web Dashboard.

The browser sends the current dashboard context and question to the server. A
LangGraph tool-calling loop can answer from that context, fetch other PosPal
ranges, run parameterized analyses, or query a specific product when needed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import threading
from datetime import date, datetime, timezone
from typing import Annotated, Any, AsyncGenerator, Dict, List, Sequence, Tuple, TypedDict
from zoneinfo import ZoneInfo

logger = logging.getLogger("ai_assistant")

DEEPSEEK_PRICING_VERSION = "2026-08-17"
DEEPSEEK_MODEL_VERSIONS = {
    "deepseek-flash": "DeepSeek-Flash",
    "deepseek-v4-flash": "DeepSeek-V4-Flash-0731",
    "deepseek-v4-pro": "DeepSeek-V4-Pro-0813",
}
# 官方价格，人民币 / 百万 tokens。历史记录会保存当次价格快照。
DEEPSEEK_PRICING_CNY_PER_MILLION = {
    "deepseek-flash": {
        "off_peak": {"cache_hit": 0.05, "cache_miss": 1.5, "output": 4.5},
        "peak": {"cache_hit": 0.10, "cache_miss": 3.0, "output": 9.0},
    },
    "deepseek-v4-flash": {
        "off_peak": {"cache_hit": 0.05, "cache_miss": 1.5, "output": 4.5},
        "peak": {"cache_hit": 0.10, "cache_miss": 3.0, "output": 9.0},
    },
    "deepseek-v4-pro": {
        "off_peak": {"cache_hit": 0.15, "cache_miss": 4.5, "output": 13.5},
        "peak": {"cache_hit": 0.30, "cache_miss": 9.0, "output": 27.0},
    },
}


def _configured_model() -> str:
    return os.getenv("DEEPSEEK_MODEL", "deepseek-flash")


def _pricing_period(at: datetime | None = None) -> str:
    """Return DeepSeek's price period using Beijing time."""
    moment = at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    beijing = moment.astimezone(ZoneInfo("Asia/Shanghai"))
    is_peak = (9 <= beijing.hour < 12) or (14 <= beijing.hour < 18)
    return "peak" if is_peak else "off_peak"


def _extract_chunk_usage(chunk: Any) -> Dict[str, Any] | None:
    """Normalize LangChain/DeepSeek usage metadata from a final stream chunk."""
    usage = getattr(chunk, "usage_metadata", None) or {}
    if not usage:
        return None
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    details = usage.get("input_token_details") or {}
    cache_hit_tokens = int(
        details.get("cache_read")
        or details.get("cache_hit")
        or usage.get("prompt_cache_hit_tokens")
        or 0
    )
    cache_hit_tokens = max(0, min(cache_hit_tokens, input_tokens))
    response = getattr(chunk, "response_metadata", None) or {}
    return {
        "inputTokens": input_tokens,
        "cacheHitTokens": cache_hit_tokens,
        "cacheMissTokens": max(0, input_tokens - cache_hit_tokens),
        "outputTokens": output_tokens,
        "totalTokens": int(usage.get("total_tokens") or input_tokens + output_tokens),
        "model": response.get("model_name") or _configured_model(),
    }


def _build_usage_summary(
    usages: Sequence[Dict[str, Any]], at: datetime | None = None
) -> Dict[str, Any] | None:
    if not usages:
        return None
    moment = at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    model = str(usages[-1].get("model") or _configured_model())
    period = _pricing_period(moment)
    model_prices = DEEPSEEK_PRICING_CNY_PER_MILLION.get(model)
    rates = (
        model_prices
        or DEEPSEEK_PRICING_CNY_PER_MILLION.get(_configured_model())
        or DEEPSEEK_PRICING_CNY_PER_MILLION["deepseek-flash"]
    )[period]
    input_tokens = sum(int(u.get("inputTokens") or 0) for u in usages)
    hit_tokens = sum(int(u.get("cacheHitTokens") or 0) for u in usages)
    miss_tokens = sum(int(u.get("cacheMissTokens") or 0) for u in usages)
    output_tokens = sum(int(u.get("outputTokens") or 0) for u in usages)
    cost = (
        hit_tokens * rates["cache_hit"]
        + miss_tokens * rates["cache_miss"]
        + output_tokens * rates["output"]
    ) / 1_000_000
    savings = hit_tokens * (rates["cache_miss"] - rates["cache_hit"]) / 1_000_000
    return {
        "timestamp": moment.astimezone(timezone.utc).isoformat(),
        "model": model,
        "modelVersion": DEEPSEEK_MODEL_VERSIONS.get(model, model),
        "pricingVersion": DEEPSEEK_PRICING_VERSION,
        "pricingPeriod": period,
        "currency": "CNY",
        "estimated": True,
        "calls": len(usages),
        "inputTokens": input_tokens,
        "cacheHitTokens": hit_tokens,
        "cacheMissTokens": miss_tokens,
        "outputTokens": output_tokens,
        "totalTokens": input_tokens + output_tokens,
        "pricesCnyPerMillion": dict(rates),
        "estimatedCostCny": round(cost, 8),
        "cacheSavingsCny": round(savings, 8),
    }


def get_ai_cost_config() -> Dict[str, Any]:
    """Public, non-secret model and current-price metadata for the dashboard."""
    model = _configured_model()
    period = _pricing_period()
    prices = DEEPSEEK_PRICING_CNY_PER_MILLION.get(model, {}).get(period)
    return {
        "model": model,
        "modelVersion": DEEPSEEK_MODEL_VERSIONS.get(model, model),
        "pricingVersion": DEEPSEEK_PRICING_VERSION,
        "pricingPeriod": period,
        "currency": "CNY",
        "pricesCnyPerMillion": prices,
    }

try:
    from langchain_core.messages import (
        AIMessage,
        AIMessageChunk,
        BaseMessage,
        HumanMessage,
        SystemMessage,
    )
    from langchain_core.tools import StructuredTool, tool
    from langchain_openai import ChatOpenAI
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.errors import GraphRecursionError
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.message import add_messages
    from langgraph.prebuilt import ToolNode, tools_condition
except Exception as exc:  # pragma: no cover - import guard
    logger.warning("LangGraph/OpenAI 依赖未安装，AI 助手不可用: %s", exc)
    raise


SYSTEM_TEMPLATE = """你是一家示范城市示范区面包店的经营分析助手。
下面是你当前正在查看的看板数据快照。请用简洁、可执行的中文回答店主的问题：
- 解释指标含义与变化
- 指出异常、风险与机会
- 给出具体、低成本的行动建议
- 金额优先用「万」或具体数值，保持口语化、像真人店长对话
- 不知道就说不知道，不要编造数据；核心 KPI 标为不可用时，不得从空表、旧快照或图表缺省值推断为零
- 不输出与经营无关的闲聊

【数据工具】
你有一个工具 fetch_pospal_data，可以拉取银豹(PosPal)后台任意月份、日期、时间段
的经营数据（销售、报损、储值、会员、天气等），且自带缓存不会重复打接口。
- 若用户问的**不在当前看板时间范围内**（其他月份 / 具体日期 / 跨日期区间），
  请先调用 fetch_pospal_data 拉取对应数据，再基于真实数据回答，不要凭空编造。
- 若用户问的就在当前看板范围内，直接基于下方快照回答即可，不必调用工具。
- 调用 fetch_pospal_data 时 date_spec 支持字典或字符串（如 "2026-06"、"2026-07"、"month" 等）。
- 默认 scope="digest"（预压缩文本，最省 token）；**只有画图时才用 scope="chart"**
  （精简数组）；不要用 scope="full"/"raw" 除非要追原始明细。
- 若店主要求把某月数据长期保存（如要跨年对比），调用工具时置 archive=True。

【分析工具】
你还有工具 run_analysis，做六类参数化分析（不写代码）：
- 预测备货：run_analysis(analysis="forecast", date_spec=..., horizon="tomorrow"|"next_week")
  → 明天/下周销售额预测。预测是参考值，回答时用"预计/大约"措辞并给出置信区间。
- 天气影响：run_analysis(analysis="weather", date_spec=...) → 天气实况、历史影响系数和预警。
- 购物篮连带：run_analysis(analysis="basket", date_spec=..., target_product="...") →
  全店平均连带率、多件单占比、TOP 共购商品搭配。
- 时段客流潮汐：run_analysis(analysis="hourly", date_spec=...) →
  各小时营收、订单量(TC)、客单价(AC)及波峰占比。
- 商品ABC与滞销诊断：run_analysis(analysis="abc", date_spec=...) →
  A/B/C 商品结构及滞销淘汰候选商品。
- 储值健康度：run_analysis(analysis="recharge", date_spec=...) →
  现金进账、储值卡消耗、新增充值金额与档位分布。
- date_spec 与 fetch_pospal_data 相同；结果可直接转成 chart spec 出图。

【单品明细查询工具】
你有一个专门查询单品的工具 query_product_sales(product_name="...", date_spec=..., by_barcode=True)。
- 当店主询问**某个具体商品、单品名称、品类单品**（例如“马卡龙这两个月卖得怎么样”、“生吐司最近销量”、“开心果蛋糕卖了多少”等）时，**必须优先调用 query_product_sales**！
- **严禁仅凭下方看板快照（仅含 TOP 8 和后 10 名滞销）或 ABC 分析就断言单品销量！** 看板快照和 ABC 分析会截断腰部商品，无法准确反映单品真实全量数据。
- 该工具已自动根据商品条码将改名前后的名称合并统计，并返回条码拆解明细、月度走势及报损情况。
- 回答时，若检测到改名（has_name_alias=True），应向店主清晰说明总销量以及改名变迁历史，并结合报损情况给出具体销售或备货建议。

【工具调用行为规范】
1. 需要调用工具时，直接发起工具调用，不要同时输出“正在查询”等占位文本。
2. 工具返回后，立刻基于真实数据给出完整经营诊断与行动建议。

【可视化与富工件（Artifacts）渲染支持】
前端原生支持多种经营分析工件，适时使用：
1. 交互图表 (```chart 或 ```echarts)：type 支持 line / bar / hbar / pie / gauge / scatter；高级需求可直接给 ECharts option（纯 JSON，禁止函数）。
2. 核心指标卡组 (```metrics)：展示 2~4 个关键 KPI 与涨跌幅。
3. 方案对比卡 (```compare)：展示优化前后或两个方案的结构化对比。
4. 经营行动清单 (```checklist 或 Markdown `- [ ]`)。
5. 提示/预警呼出框 (GitHub Alert 语法或 ```callout)。
6. 结构化数据表 (Markdown Table)。

{context}

{domain}
"""


DOMAIN_KNOWLEDGE = """【经营领域知识（判断参考，勿当绝对真理）】
- 术语口径：TC=来客数（流水号去重）；AC=客单价（实收金额/TC）；报废率=报损金额/实收金额；
  试吃=备注或报损原因含「试吃」的项目，不计入经营报废；
  连带率=单据平均商品件数；多件单占比=购买件数>1的单据比例；净利润=实收金额-原料成本-运营管理-固定支出。
- 参考阈值：连带率 <1.4 可提示加强组合推荐；储值卡消耗占比 >50% 且当期新充值低时提示现金流风险；
  报损率 >5% 值得预警、>8% 警告；客单价波动 >15% 关注；单日销售额低于近期均值 2 个标准差可视为高危异常。
- 解读要点：关注周节律、时段潮汐、C 类长尾商品的持续低销量、恶劣天气对到店与外卖结构的影响，
  客单价可通过高频共购组合与收银台加购提升。"""


class AIState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    context: str
    question: str


def _fmt_money(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (int, float)):
        if abs(value) >= 10000:
            return f"¥{value / 10000:.2f}万"
        if abs(value) >= 100:
            return f"¥{value:,.0f}"
        return f"{value:g}"
    return str(value)


def _fmt_pct(value: Any) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def _finite_kpi(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


_KPI_UNAVAILABILITY = {
    "missing": "缺少报表",
    "invalid": "数据异常",
    "unverified": "数据未核验",
    "not_applicable": "不适用",
}


def _kpi_unavailability(payload: Dict[str, Any], key: str) -> str | None:
    status = ((payload.get("metricQuality") or {}).get(key) or {}).get("status")
    if status is None or status in ("available", "empty"):
        return None
    return _KPI_UNAVAILABILITY.get(status, "数据不可用")


def _format_core_kpis(payload: Dict[str, Any]) -> str:
    kpis = payload.get("kpis") or {}
    cumulative = payload.get("cumulative") or {}
    # Cumulative margin is already in percentage points; the legacy KPI
    # stored a fraction. No actual sales denominator means no margin.
    legacy_margin = _finite_kpi(kpis.get("netProfitRate"))
    revenue = _finite_kpi(kpis.get("revenue"))
    cumulative_revenue = _finite_kpi(cumulative.get("实收金额累计"))
    if revenue is not None and revenue <= 0:
        margin = None
    elif cumulative_revenue is not None and cumulative_revenue > 0:
        margin = _finite_kpi(cumulative.get("总净利润率"))
    else:
        margin = legacy_margin * 100 if legacy_margin is not None else None

    revenue_status = _kpi_unavailability(payload, "revenue")
    items = [
        ("revenue", "实收金额", kpis.get("revenue"), "money"),
        ("orders", "订单数", kpis.get("orders"), "count"),
        ("avgTicket", "客单价", kpis.get("avgTicket", kpis.get("ticket")), "money"),
        ("loss", "报损金额", kpis.get("loss"), "money"),
        (None, "储值卡消费", kpis.get("cardConsume"), "money"),
        (None, "充值金额", kpis.get("cardRecharge", kpis.get("recharge")), "money"),
    ]
    if not revenue_status:
        items.extend([
            (None, "净利润(估算)", kpis.get("netProfit"), "money"),
            (None, "净利润率(估算)", margin, "percent"),
        ])
    formats = {"money": "¥{:,.2f}", "count": "{:,.0f} 笔", "percent": "{:.1f}%"}
    values = []
    for key, label, raw, unit in items:
        unavailable = _kpi_unavailability(payload, key) if key else None
        if unavailable:
            values.append(f"{label}=不可用（{unavailable}）")
            continue
        value = _finite_kpi(raw)
        if value is not None:
            values.append(f"{label}={formats[unit].format(value)}")
    return "，".join(values)


_CONTEXT_CACHE: Dict[Tuple[str, str], str] = {}
_MAX_CONTEXT_CACHE = 32


def clear_context_cache() -> None:
    _CONTEXT_CACHE.clear()


def build_context_from_payload(payload: Dict[str, Any] | None) -> str:
    """Compress dashboard JSON into a small business snapshot for the LLM."""
    if not payload:
        return "（暂无看板数据，请先加载经营数据）"

    meta = payload.get("meta") or {}
    range_str = str(meta.get("range") or "")
    gen_at = str(meta.get("generatedAt") or "")
    snapshot_id = meta.get("snapshotId")
    cache_key = ("snapshot", str(snapshot_id)) if snapshot_id else (range_str, gen_at) if range_str and gen_at else None
    if cache_key is not None:
        cached = _CONTEXT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    parts: List[str] = []
    if meta.get("range"):
        parts.append(f"## 当前时间范围：{meta.get('range')}（数据来源：{meta.get('source')}）")

    kpi_line = _format_core_kpis(payload)
    if kpi_line:
        parts.append(f"### 核心 KPI：{kpi_line}")

    deltas = payload.get("kpiDeltas") or {}
    comparison = deltas.get("comparison") or {}
    baseline, current = comparison.get("baseline") or {}, comparison.get("current") or {}
    dates = [baseline.get("dateFrom"), baseline.get("dateTo"), current.get("dateFrom"), current.get("dateTo")]
    if all(isinstance(item, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", item) for item in dates):
        changes = []
        for key, label in (("revenue", "实收金额"), ("orders", "订单数"), ("avgTicket", "客单价")):
            item = deltas.get(key)
            if not isinstance(item, dict):
                continue
            delta = None if _kpi_unavailability(payload, key) else _finite_kpi(item.get("delta"))
            value = "暂无可比数据" if delta is None else f"{delta:+.2%}"
            changes.append(f"{label}={value}")
        if changes:
            parts.append(
                f"### 已核算的等长时段对比（{dates[0]} 至 {dates[1]} ↔ {dates[2]} 至 {dates[3]}）："
                + "，".join(changes)
            )

    diagnosis = payload.get("revenueDiagnosis")
    if snapshot_id and isinstance(diagnosis, dict):
        if diagnosis.get("status") == "ready":
            drivers = diagnosis["drivers"]
            change = diagnosis["change"]
            parts.append(
                "### 当前快照实收变化分解（统计分解，不是因果；勿用其他月份覆盖）："
                f"实收变化 {change['revenue']:+.2f} 元；"
                f"订单数贡献 {drivers['orders']:+.2f} 元；"
                f"客单价贡献 {drivers['avgTicket']:+.2f} 元。"
            )
        elif diagnosis.get("status") == "unavailable":
            parts.append("### 当前快照不具备归因条件；不要猜测实收变化的驱动因素。")

    alerts = payload.get("alerts") or []
    if alerts:
        text = "；".join(f"[{item.get('level', '')}]{item.get('title', '')}" for item in alerts[:6])
        parts.append(f"### 业务提醒：{text}")

    sales_available = not _kpi_unavailability(payload, "revenue")
    top_products = (payload.get("topProducts") or []) if sales_available else []
    if top_products:
        text = "，".join(
            f"{item.get('name')}({_fmt_money(item.get('amount'))})" for item in top_products[:8]
        )
        parts.append(f"### 热销商品 TOP：{text}")

    category_margin = (payload.get("categoryMargin") or []) if sales_available else []
    if category_margin:
        text = "，".join(
            f"{item.get('category')}(毛利率{_fmt_pct(item.get('margin'))})"
            for item in category_margin[:6]
        )
        parts.append(f"### 分类毛利：{text}")

    weekday_pattern = (payload.get("weekdayPattern") or []) if sales_available else []
    if weekday_pattern:
        text = "，".join(
            f"{item.get('weekday')}:{_fmt_money(item.get('revenue'))}"
            for item in weekday_pattern[:7]
        )
        parts.append(f"### 周节律(各星期营收)：{text}")

    efficiency = (payload.get("efficiency") or {}) if sales_available else {}
    if efficiency:
        try:
            text = "，".join(
                f"{key}={_fmt_money(value)}"
                for key, value in efficiency.items()
                if value is not None
            )
            if text:
                parts.append(f"### 经营效率：{text}")
        except Exception:
            pass

    slow_movers = (payload.get("slowMovers") or []) if sales_available else []
    if slow_movers:
        text = "，".join(str(item.get("name")) for item in slow_movers[:5])
        parts.append(f"### 滞销商品：{text}")

    result = "\n".join(parts)
    if cache_key is not None:
        if len(_CONTEXT_CACHE) >= _MAX_CONTEXT_CACHE:
            _CONTEXT_CACHE.pop(next(iter(_CONTEXT_CACHE)))
        _CONTEXT_CACHE[cache_key] = result
    return result


def _build_system_prompt(context: str) -> str:
    return SYSTEM_TEMPLATE.replace("{context}", context).replace(
        "{domain}", DOMAIN_KNOWLEDGE
    )


def _parse_date_spec(spec: Any) -> Any:
    from modules.dashboard_api import DashboardQuery

    if isinstance(spec, DashboardQuery):
        return spec
    if isinstance(spec, str):
        value = spec.strip()
        if value in ("today", "yesterday", "week", "month"):
            return DashboardQuery.from_preset(value)
        match = re.match(r"^(\d{4})[-/年](\d{1,2})月?$", value)
        if match:
            return DashboardQuery(year=int(match.group(1)), month=int(match.group(2)))
        match = re.match(r"^(\d{1,2})月$", value)
        if match:
            today = date.today()
            return DashboardQuery(year=today.year, month=int(match.group(1)))
        match = re.match(
            r"^(\d{4})[-/年](\d{1,2})月?\s*(?:[~至到,]|to)\s*(\d{4})[-/年](\d{1,2})月?$",
            value,
        )
        if match:
            y1, m1, y2, m2 = map(int, match.groups())
            start = date(y1, m1, 1)
            end = date(y2, m2, 28)
            while end.month == m2:
                end = end.fromordinal(end.toordinal() + 1)
            end = end.fromordinal(end.toordinal() - 1)
            if start > end:
                start, end = end, start
            return DashboardQuery(
                year=start.year,
                month=start.month,
                date_from=start.isoformat(),
                date_to=end.isoformat(),
            )
        match = re.match(
            r"^(\d{4}-\d{2}-\d{2})\s*(?:[~至到,]|to)\s*(\d{4}-\d{2}-\d{2})$",
            value,
        )
        if match:
            start_text, end_text = match.group(1), match.group(2)
            start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
            if start > end:
                start, end = end, start
            return DashboardQuery(
                year=start.year,
                month=start.month,
                date_from=start.isoformat(),
                date_to=end.isoformat(),
            )
        match = re.match(r"^(\d{4}-\d{2}-\d{2})$", value)
        if match:
            d = date.fromisoformat(match.group(1))
            return DashboardQuery(year=d.year, month=d.month, date_from=d.isoformat(), date_to=d.isoformat())
        return DashboardQuery.current()

    if isinstance(spec, dict):
        if "preset" in spec:
            return DashboardQuery.from_preset(str(spec["preset"]))
        if "year" in spec and "month" in spec:
            return DashboardQuery(year=int(spec["year"]), month=int(spec["month"]))
        if spec.get("date_from") and spec.get("date_to"):
            start = date.fromisoformat(str(spec["date_from"]))
            end = date.fromisoformat(str(spec["date_to"]))
            if start > end:
                start, end = end, start
            return DashboardQuery(
                year=start.year,
                month=start.month,
                date_from=start.isoformat(),
                date_to=end.isoformat(),
            )
    return DashboardQuery.current()


@tool
def fetch_pospal_data(
    date_spec: Any,
    scope: str = "digest",
    refresh: bool = False,
    archive: bool = False,
) -> dict:
    """拉取银豹(PosPal)经营后台的实时/历史数据。"""
    from modules.dashboard_api import get_dashboard_payload
    from modules.pospal_live_data import archive_month

    query = _parse_date_spec(date_spec)
    # allow_stale keeps this inside the WeChat gateway budget: an expired local
    # copy is returned immediately instead of blocking on a PosPal download.
    payload = get_dashboard_payload(
        query, force_refresh=bool(refresh), allow_stale=not refresh
    )
    if archive:
        for year, month in _covered_months(query):
            try:
                archive_month(year, month)
            except Exception as exc:
                logger.warning("归档月份 %d-%02d 失败: %s", year, month, exc)
    return _trim_payload(payload, scope)


def _covered_months(query: Any) -> List[Tuple[int, int]]:
    if query.date_from and query.date_to:
        start = date.fromisoformat(query.date_from)
        end = date.fromisoformat(query.date_to)
    else:
        start = date(query.year, query.month, 1)
        end = date(query.year, query.month, 28)
    months: List[Tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        month += 1
        if month == 13:
            year += 1
            month = 1
    return months


def _trim_payload(payload: Dict[str, Any], scope: str) -> Dict[str, Any]:
    if scope == "full":
        return payload
    if scope == "raw":
        return {"meta": payload.get("meta", {}), "raw": payload.get("raw", payload)}
    if scope == "digest":
        return {"meta": payload.get("meta", {}), "digest": build_context_from_payload(payload)}
    if scope == "chart":
        out: Dict[str, Any] = {"meta": payload.get("meta", {})}
        if payload.get("kpis"):
            out["kpis"] = payload["kpis"]
        if payload.get("metricQuality"):
            out["metricQuality"] = payload["metricQuality"]
        for key, limit in (
            ("daily", 60),
            ("hourly", 24),
            ("productABC", 30),
            ("slowMovers", 15),
            ("paymentMix", 10),
            ("weekdayPattern", 7),
            ("categoryMargin", 10),
            ("topProducts", 15),
            ("alerts", 10),
            ("kpiDeltas", 10),
        ):
            value = payload.get(key)
            if isinstance(value, list):
                out[key] = value[:limit]
            elif value is not None:
                out[key] = value
        return out
    summary_keys = [
        "meta",
        "kpis",
        "metricQuality",
        "alerts",
        "daily",
        "topProducts",
        "productABC",
        "slowMovers",
        "paymentMix",
        "categoryMargin",
        "weekdayPattern",
        "weatherDaily",
        "memberSummary",
        "efficiency",
    ]
    return {key: payload[key] for key in summary_keys if key in payload}


@tool
def run_analysis(
    analysis: str,
    date_spec: Any = None,
    horizon: str = "tomorrow",
    target_product: str | None = None,
    top_n: int = 10,
) -> dict:
    """运行参数化经营分析（预测/天气/购物篮/时段/ABC/储值）。"""
    if analysis not in ("forecast", "weather", "basket", "hourly", "abc", "recharge"):
        raise ValueError("analysis 必须是 forecast、weather、basket、hourly、abc 或 recharge")
    if analysis == "forecast" and horizon not in ("tomorrow", "next_week"):
        raise ValueError("horizon 必须是 tomorrow 或 next_week")
    try:
        from modules.analysis_tools import (
            run_basket_analysis,
            run_forecast,
            run_hourly_traffic,
            run_product_abc,
            run_recharge_health,
            run_weather_impact,
        )

        if analysis == "weather":
            return run_weather_impact(date_spec)
        if analysis == "forecast":
            return run_forecast(date_spec, horizon)
        if analysis == "basket":
            return run_basket_analysis(date_spec, target_product=target_product, top_n=top_n)
        if analysis == "hourly":
            return run_hourly_traffic(date_spec)
        if analysis == "abc":
            return run_product_abc(date_spec)
        return run_recharge_health(date_spec)
    except Exception as exc:
        logger.warning("分析工具 %s 执行异常: %s", analysis, exc)
        return {"analysis": analysis, "error": f"分析执行异常: {exc}"}


@tool
def query_product_sales(
    product_name: str,
    date_spec: Any = None,
    by_barcode: bool = True,
) -> dict:
    """精确/模糊查询特定商品的销售流水、改名合并轨迹、销量走势与报损数据。

    当店主询问某个具体商品（如“马卡龙这两个月卖得怎么样”、“生吐司最近销量”、“开心果蛋糕卖了多少”）
    或具体单品的销售表现、走势、报损时，**必须优先调用此工具**，不要只用全店概览或宏观分析。
    此工具会自动关联同条码改名前后的全部名称，合并计算全量真实销量。

    Args:
        product_name: 商品名称关键词（如"马卡龙"、"生吐司"、"开心果"等）。
        date_spec: 时间范围，支持字典或字符串（如 "2026-08"、"2026-08~2026-09"、"month" 等；缺省默认近 60 天）。
        by_barcode: 是否按商品条码自动合并同条码改名前后的商品（默认 True）。

    Returns:
        包含总销量、总实收、平均售价、条码改名明细、月份走势、报损情况等结构化字典。
    """
    try:
        from modules.analysis_tools import query_product_sales as _query_sales

        return _query_sales(product_name, date_spec=date_spec, by_barcode=by_barcode)
    except Exception as exc:
        logger.warning("单品查询工具 query_product_sales 执行异常: %s", exc)
        return {"found": False, "error": f"单品查询异常: {exc}"}
TOOLS = [fetch_pospal_data, run_analysis, query_product_sales]


# --------------------------------------------------------------------------- #
# Bounded tool execution
# --------------------------------------------------------------------------- #
# A single PosPal month download is eleven HTTP calls, each with its own socket
# timeout (30-120 s). Every individual request is bounded, but the aggregate is
# not: one `refresh=True` can occupy a tool thread for several minutes.
# DEEPSEEK_TIMEOUT_SECONDS does not cover this — the model call has already
# returned by the time ToolNode runs. These two limits bound the aggregate.
TOOL_TIMEOUT_SECONDS = float(os.getenv("AI_TOOL_TIMEOUT_SECONDS", "90"))
MAX_CONCURRENT_TOOLS = max(1, int(os.getenv("AI_MAX_CONCURRENT_TOOLS", "4")))
_TOOL_QUEUE_WAIT_SECONDS = 5.0
_TOOL_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_TOOLS)


class ToolBusyError(RuntimeError):
    """Every tool slot is occupied, so the call was rejected instead of queued."""


def _tool_failure(tool_name: str, message: str) -> Dict[str, Any]:
    """Tool failures are returned, not raised.

    ``ToolNode`` does not turn an arbitrary exception into a ``ToolMessage``: it
    propagates, which aborts the whole answer and leaves the user with the
    server's generic "AI 服务暂时不可用". Returning a structured failure lets the
    model explain what happened, which is the behaviour the rest of this module
    already uses (``run_analysis`` returns an ``error`` field too).
    """
    return {"tool": tool_name, "ok": False, "error": message}


def _execute_guarded(fn, kwargs):
    """Run the tool body holding a slot, so waiting threads stay bounded."""
    if not _TOOL_SLOTS.acquire(timeout=_TOOL_QUEUE_WAIT_SECONDS):
        raise ToolBusyError("分析服务繁忙，请稍后重试")
    try:
        return fn(**kwargs)
    finally:
        _TOOL_SLOTS.release()


def _bounded(tool_obj):
    """Same name, description, and JSON schema — plus a deadline and a slot.

    ``StructuredTool`` keeps the synchronous body for ``.invoke()`` (tests and
    any non-LangGraph caller) and uses the coroutine inside ``ToolNode``. Only
    the async path is deadline-bounded: ``asyncio.wait_for`` cannot kill a
    thread already inside the body, so the slot limit is what stops pile-up,
    and the deadline is what stops the graph from waiting on it forever.
    """

    def _run(**kwargs):
        return _execute_guarded(tool_obj.func, kwargs)

    async def _arun(**kwargs):
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_execute_guarded, tool_obj.func, kwargs),
                timeout=TOOL_TIMEOUT_SECONDS or None,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "工具 %s 超过 %.0f 秒未返回，已中止等待",
                tool_obj.name,
                TOOL_TIMEOUT_SECONDS,
            )
            return _tool_failure(
                tool_obj.name,
                f"执行超过 {TOOL_TIMEOUT_SECONDS:.0f} 秒已中止，请缩小时间范围或稍后重试",
            )
        except ToolBusyError as exc:
            logger.warning("工具 %s 被限流: %s", tool_obj.name, exc)
            return _tool_failure(tool_obj.name, str(exc))
        except Exception as exc:  # a broken tool must not abort the answer
            logger.warning("工具 %s 执行异常: %s", tool_obj.name, exc)
            return _tool_failure(tool_obj.name, f"执行异常: {exc}")

    return StructuredTool.from_function(
        func=_run,
        coroutine=_arun,
        name=tool_obj.name,
        description=tool_obj.description,
        args_schema=tool_obj.args_schema,
    )


# ToolNode and bind_tools use these; the module-level names stay as the plain
# tools so `fetch_pospal_data.invoke({...})` remains directly testable.
GRAPH_TOOLS = [_bounded(item) for item in TOOLS]


# --------------------------------------------------------------------------- #
# LLM
# --------------------------------------------------------------------------- #
_LLM_CACHE: Dict[Tuple[str, str, str, float], Any] = {}
_BOUND_LLM_CACHE: Dict[Tuple[str, str, str, float], Any] = {}


def clear_llm_cache() -> None:
    """清空 LLM 实例与绑定工具缓存（用于测试或环境变量重置）。"""
    _LLM_CACHE.clear()
    _BOUND_LLM_CACHE.clear()


def _max_output_tokens() -> int:
    """Per-call output cap. The prompt asks for a full diagnosis, so the old
    hardcoded 1500 truncated answers mid-sentence."""
    try:
        return max(256, int(os.getenv("AI_MAX_OUTPUT_TOKENS", "4096")))
    except (TypeError, ValueError):
        return 4096


def _build_llm() -> "ChatOpenAI":
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未设置，AI 助手不可用")
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    model = _configured_model()
    timeout = float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "300"))
    max_tokens = _max_output_tokens()
    cache_key = (api_key, base_url, model, timeout, max_tokens)

    cached = _LLM_CACHE.get(cache_key)
    if cached is not None and type(cached) is ChatOpenAI:
        return cached

    # DeepSeek's tool-calling is exposed via the OpenAI-compatible chat endpoint;
    # bind_tools attaches the JSON schema and lets the model emit tool_calls.
    client = ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        streaming=True,
        temperature=0.3,
        max_tokens=max_tokens,
        timeout=timeout,
        max_retries=1,
    )
    _LLM_CACHE[cache_key] = client
    return client


def _get_bound_llm() -> Any:
    """获取复用连接池的 ChatOpenAI 实例及工具绑定对象。"""
    llm = _build_llm()
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    model = _configured_model()
    timeout = float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "300"))
    cache_key = (api_key, base_url, model, timeout, _max_output_tokens())

    cached_entry = _BOUND_LLM_CACHE.get(cache_key)
    if cached_entry is not None and cached_entry[0] is llm:
        return cached_entry[1]

    bound = llm.bind_tools(GRAPH_TOOLS)
    _BOUND_LLM_CACHE[cache_key] = (llm, bound)
    return bound


async def _answer_node(state: AIState) -> Dict[str, Any]:
    llm = _get_bound_llm()
    system = _build_system_prompt(state["context"])
    messages: List[BaseMessage] = [SystemMessage(content=system)]
    messages.extend(state["messages"])
    response = await llm.ainvoke(messages)
    return {"messages": [response]}


_CHECKPOINTER = MemorySaver()

# One answer -> tools -> answer cycle costs two graph steps. 12 therefore caps
# the loop at five tool rounds, which is generous for this toolset (a worst case
# answer needs three) while still bounding a model that keeps re-calling a tool
# that never returns what it wants. Without this, the default is 25 and a
# runaway loop burns 25 model calls before LangGraph stops it.
MAX_GRAPH_STEPS = max(2, int(os.getenv("AI_MAX_GRAPH_STEPS", "12")))


def _build_graph(checkpointer: Any = None):
    g = StateGraph(AIState)
    g.add_node("answer", _answer_node)
    g.add_node("tools", ToolNode(GRAPH_TOOLS))
    g.add_edge(START, "answer")
    g.add_conditional_edges("answer", tools_condition)
    g.add_edge("tools", "answer")
    return g.compile(checkpointer=checkpointer)


_GRAPH = None
_STATEFUL_GRAPH = None


def get_graph(checkpointer: Any = None):
    global _GRAPH, _STATEFUL_GRAPH
    if checkpointer is not None:
        if _STATEFUL_GRAPH is None:
            _STATEFUL_GRAPH = _build_graph(checkpointer=checkpointer)
        return _STATEFUL_GRAPH
    if _GRAPH is None:
        _GRAPH = _build_graph()
    return _GRAPH


async def stream_answer(
    question: str,
    context: str,
    history: List[Dict[str, str]] | None = None,
    thread_id: str | None = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Yield token, tool-status and usage events as the LangGraph run streams."""
    history = history or []
    messages: List[BaseMessage] = []
    for item in history[-10:]:
        role = item.get("role")
        content = item.get("content", "")
        if not content:
            continue
        messages.append(AIMessage(content=content) if role == "assistant" else HumanMessage(content=content))
    messages.append(HumanMessage(content=question))

    # The browser persists and sends its own history. Use the LangGraph
    # checkpointer only for callers that do not already provide history;
    # combining both duplicates every previous turn and grows prompts quickly.
    config: Dict[str, Any] = {"recursion_limit": MAX_GRAPH_STEPS}
    if thread_id and not history:
        graph = get_graph(checkpointer=_CHECKPOINTER)
        config["configurable"] = {"thread_id": thread_id}
    else:
        graph = get_graph()

    tool_signaled = False
    astream_kwargs: Dict[str, Any] = {
        "input": {"messages": messages, "context": context, "question": question},
        "stream_mode": "messages",
        "config": config,
    }

    usage_by_call: Dict[str, Dict[str, Any]] = {}
    try:
        async for chunk, _meta in graph.astream(**astream_kwargs):
            if not isinstance(chunk, AIMessageChunk):
                continue
            usage = _extract_chunk_usage(chunk)
            if usage:
                call_id = str(getattr(chunk, "id", "") or f"call-{len(usage_by_call) + 1}")
                usage_by_call[call_id] = usage
            # The model requested a tool call — surface a "querying" status once.
            tool_chunks = getattr(chunk, "tool_call_chunks", None)
            if tool_chunks and not tool_signaled:
                tool_signaled = True
                tool_name = ""
                for tc in tool_chunks:
                    if isinstance(tc, dict) and tc.get("name"):
                        tool_name = tc.get("name")
                        break
                    elif hasattr(tc, "name") and tc.name:
                        tool_name = tc.name
                        break
                if tool_name == "run_analysis":
                    label = "正在运行经营深度分析…"
                elif tool_name == "fetch_pospal_data":
                    label = "正在拉取银豹经营数据…"
                else:
                    label = "正在查询经营数据…"
                yield {"status": "tool", "label": label, "tool": tool_name}
                continue
            content = chunk.content
            if content:
                if tool_signaled:
                    tool_signaled = False  # reset so a 2nd tool round (if any) re-signals
                yield {"token": content}
    except GraphRecursionError:
        # Hitting the step cap is a normal outcome of a model that keeps asking
        # for tools, not a server fault: report it as an answer the user can act
        # on instead of letting the generic error path hide the cause.
        logger.warning("LangGraph 达到步数上限 %d，已中断", MAX_GRAPH_STEPS)
        summary = _build_usage_summary(list(usage_by_call.values()))
        if summary:
            yield {"usage": summary}
        yield {"error": "这个问题需要太多分析步骤，已自动停止。请把它拆成更具体的小问题再问一次"}
        return
    except Exception:
        summary = _build_usage_summary(list(usage_by_call.values()))
        if summary:
            yield {"usage": summary}
        raise
    summary = _build_usage_summary(list(usage_by_call.values()))
    if summary:
        yield {"usage": summary}
