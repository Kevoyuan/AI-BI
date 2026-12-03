# AI-BI

> 基于 LangGraph、确定性分析工具和弹性 POS 数据层的对话式零售 BI。

[English](README.md) · [简体中文](README_zh.md)

**AI-BI** 是一套面向零售经营的对话式分析系统：业务看板 + **LangGraph ReAct
Agent**。Agent 读取当前经营上下文，在需要更多数据时调用确定性的分析工具，
并同时输出自然语言解释与结构化可视化结果。

核心设计原则一句话：**让 LLM 决定「该看什么」，把所有业务计算留在显式、可测试的
Python 函数里。** 模型只在参数化工具之间做选择，不执行任何生成代码。

> 本仓库由私有实际运营系统抽取并脱敏而来。所有品牌标识、坐标、AppID、服务名与
> 凭据均为占位值，内置数据集为合成标签快照。详见
> [项目来源与范围](#项目来源与范围)。

## 三个外部约束决定了架构形态

这个代码库里大部分「看起来奇怪」的设计，都来自三个外部约束，而不是偏好。
完整推理见 [`docs/decisions.md`](docs/decisions.md)。

<p align="center">
  <img src="docs/images/constraint_decisions.svg" alt="三个外部约束如何决定架构形态：网关 15 秒硬超时、小程序无法消费 SSE、模型可能循环或挂起" width="100%" />
</p>

**1. 网关 15 秒硬超时。** 微信 `callContainer` 网关约 15 秒中断请求（错误码
`102002`）。一次冷启动的看板请求要登录 POS、下载六份报表、解析 Excel、再调气象
接口——远超这个预算。所以缓存从不阻塞请求：命中 `ready` 或 `stale` 都立即返回并
在后台线程刷新；完全没有缓存时返回 HTTP `202` 让客户端轮询；启动时预热热点查询。
→ [ADR-2](docs/decisions.md#adr-2-serve-stale-data-immediately-refresh-in-the-background)

**2. 小程序无法消费流式响应。** 同一个网关的私有协议不能消费 SSE，而一次完整的
模型回答经常超过 15 秒。所以浏览器走 SSE，小程序走 `202 + jobId` 轮询；任务注册表
可选通过原子文件存储在多副本间共享状态。
→ [ADR-3](docs/decisions.md#adr-3-async-job-polling-for-streaming-hostile-clients)

**3. 模型可能循环或挂起。** 单个月份的 POS 下载是 11 个 HTTP 请求，总耗时无上限。
所以 Agent 运行在三重独立限制之下——单工具截止时间、并发槽位、显式图步数上限；
所有失败都返回结构化数据让模型解释，而不是抛异常中断整条回答。
→ [ADR-4](docs/decisions.md#adr-4-tool-failures-are-data-not-exceptions)

## 这个项目展示了什么？

- **Agentic AI 编排**：使用 LangGraph `StateGraph`、`ToolNode`、`tools_condition` 和可选的服务器端 Checkpoint。
- **Tool-grounded analytics**：LLM 不直接生成任意计算代码，而是调用明确、可测试的业务分析工具。
- **零售领域分析能力**：销售预测、天气影响、购物篮分析、分时销售模式、商品 ABC、储值健康度，以及单品销售查询。
- **流式 AI 交互**：通过 Server-Sent Events（SSE）将生成中的回答持续推送到浏览器。
- **异步任务回退**：流式响应不可用的环境（如微信小程序）改用 `202 + jobId + 轮询`，由后台任务队列承接；配置共享任务目录后，任一副本都能应答轮询。
- **有界的 Agent 运行时**：单工具截止时间、工具并发槽位、显式图步数上限——数据源变慢或模型反复调工具时，退化成一条可读的提示，而不是卡住整个请求。
- **结构化 AI 输出**：支持 ECharts 图表、KPI 卡片、方案对比、行动清单、预警和表格。
- **低延迟缓存调度**：后台预热、`allow_stale` 过期即返、按最旧条目淘汰的容量上限，以及进程内并发保护。
- **三种部署形态**：本地进程、Vercel Serverless 函数、微信云托管容器（含网关身份鉴权）。Vercel 入口只提供认证与 `/api/dashboard`：AI 路由依赖 SSE 与常驻任务表，因此未接入该形态。
- **自动化测试**：覆盖 Agent 工具循环、分析工具、缓存行为、HTTP/SSE 边界、云托管鉴权、Vercel 登录流程和前端渲染。
- **源自真实运营系统的架构**：将私有零售经营流程中的核心架构安全地抽取为可公开复现的 Showcase。

---

## 系统概览

<p align="center">
  <img src="docs/images/system_architecture.svg" alt="AI-BI 系统架构" width="100%" />
</p>

```text
浏览器 Dashboard                    微信小程序（契约层）
  ├── GET  /api/dashboard            ├── POST /api/ai/chat-json → 202 jobId
  └── POST /api/ai/chat (SSE)        └── GET  /api/ai/result?jobId=
         │                                        │
         └───────────────┬────────────────────────┘
                         ▼
        CloudRun 入口（网关身份 + 白名单）
         ├── GET  /healthz
         ├── GET  /api/warmup
         └── GET  /api/ai/cost-config
                         │
                         ▼
        Python HTTP Server
         ├── Dashboard 指标聚合
         ├── 缓存调度（预热 / stale / 202 building）
         ├── 后台 AI 任务队列
         └── LangGraph ReAct Agent
                  │
                  ├── 当前 Dashboard 上下文
                  ├── fetch_pospal_data(...)
                  ├── run_analysis(...)
                  └── query_product_sales(...)
                          │
                          ▼
                 forecast / weather / basket
                 hourly / abc / recharge
                         │
                         ▼
        弹性数据层
         ├── 内存缓存
         ├── Parquet 缓存
         └── 仓库内置的脱敏预热数据
```

- **Dashboard：** 浏览器 → Dashboard API → 缓存 / Live POS 数据。
- **AI：** 浏览器 → SSE → LangGraph → 确定性工具 → 流式文本与可视化 Artifact。

| 层级 | 主要文件 | 职责 |
|---|---|---|
| Web UI | `web_dashboard/` | Dashboard、AI 对话抽屉、Artifact 渲染、ECharts 可视化 |
| 小程序契约层 | `miniprogram/utils/`, `miniprogram/pages/ai/ai.js` | 请求封装、202 轮询、AI 输出渲染（不含 WXML/WXSS） |
| HTTP/SSE 服务 | `web_dashboard_server.py` | 静态资源、六个 API 路由、SSE 流、请求体与缓存上限 |
| 云托管入口 | `cloudrun_server.py` | 微信网关身份校验、OpenID 白名单、共享密码解锁 |
| Vercel 入口 | `api/index.py` | 单密码登录页、Cookie 签发、Serverless 适配 |
| 缓存调度 | `modules/dashboard_cache.py` | 后台预热、TTL 判定、`allow_stale` 降级、容量淘汰 |
| 后台任务 | `modules/ai_jobs.py` | 异步 AI 任务快照与过期清理 |
| Agent 编排 | `modules/ai_assistant.py` | LangGraph State、ReAct 循环、Tool Calling、流式回答、用量计费 |
| 分析工具 | `modules/analysis_tools.py` | 参数化零售分析入口与单品查询 |
| BI 聚合 | `modules/dashboard_api.py` | Dashboard 指标与业务数据聚合 |
| 数据访问 | `modules/pospal_live_data.py`, `modules/pospal_*.py` | POS 接入、三级缓存、配额保护、门店时区 |
| 脱敏 | `modules/privacy.py` | 会员、订单、支付等标识符替换 |
| 天气 | `modules/weather_api.py` | Open-Meteo 接入 |
| 测试 | `tests/` | Python Agent/后端测试与 Node.js 前端回归测试 |

| 能力 | 说明 |
|---|---|
| 销售预测 | 基于历史销售预测明日 / 下周销售 |
| 天气影响 | 分析天气变化与销售表现的关系 |
| 购物篮分析 | 找出高频共购商品和连带机会 |
| 分时销售 | 识别各小时营收、客流和客单价高峰 |
| 商品 ABC | 区分核心商品与滞销候选 |
| 储值健康度 | 分析充值流入与储值消费 |
| 单品明细 | 查询具体商品，合并同条码改名记录，并查看趋势与报损 |

Agent 还可以输出 ECharts、KPI 卡片、方案对比、Checklist、Callout 和 Markdown 表格等结构化结果。

## 核心模块

```text
web_dashboard/                 Dashboard + Artifact Renderer
web_dashboard_server.py        HTTP API + SSE Streaming
modules/ai_assistant.py        LangGraph Agent + Tool Routing
modules/analysis_tools.py      确定性零售分析工具
modules/dashboard_api.py       BI 指标聚合
modules/pospal_live_data.py    POS 接入 + Cache/Fallback
modules/weather_api.py         天气数据接入
skills/                        领域分析逻辑
tests/                         Python + 前端回归测试
```

Agent 会先接收压缩后的 Dashboard 经营快照。如果当前上下文已经足够回答，就直接生成结果；如果用户询问其他时间范围或需要更深入的专项分析，则调用对应工具。

### 状态与会话记忆

默认情况下，会话历史由浏览器管理。浏览器在本地持久化会话，并在每次请求中携带最近 10 条消息；服务端会再次校验和截断。进程内 `MemorySaver` 只适用于提供 `thread_id` 且不携带 history 的服务端调用，普通 Web UI 不会启用它。

浏览器历史仍然支持类似这样的多轮问题：

```text
“上个月哪些商品表现比较弱？”
“那周末呢？”
“基于这个结果，哪些商品可以考虑下架？”
```

会话状态与业务数据检索逻辑分离，使 Tool Layer 更容易测试，也更容易定位问题。

### 为什么使用参数化工具，而不是让 LLM 直接生成 Python？

AI-BI 让模型从明确的工具集合中进行选择，而具体业务计算仍由确定性的 Python 函数执行。

这样有三个直接好处：

1. **可复现**：相同工具参数沿用相同的计算路径。
2. **更安全**：模型不会直接执行任意生成的 Python 代码。
3. **可测试**：业务计算可以独立于 LLM 做单元测试。

---

## 六类零售分析能力

| 能力 | 示例调用 | 输出 |
|---|---|---|
| **销售预测** | `run_analysis(analysis="forecast", horizon="tomorrow")` | 基于近期历史的短期销售预测与置信区间 |
| **天气影响** | `run_analysis(analysis="weather")` | 历史天气与销售关系及相关经营信号 |
| **购物篮分析** | `run_analysis(analysis="basket", target_product="...")` | 共购商品、连带率、多件单占比、Lift |
| **分时销售模式** | `run_analysis(analysis="hourly")` | 各小时营收、订单量、客单价及早中晚高峰 |
| **商品 ABC** | `run_analysis(analysis="abc")` | 基于收入贡献的 A/B/C 分类及滞销候选商品 |
| **储值健康度** | `run_analysis(analysis="recharge")` | 新增充值、储值消费及现金流相关指标 |

这些工具刻意比通用 Code Interpreter 更窄。目标不是让 LLM 随意“写分析代码”，而是把可审核、可测试、可复用的业务计算暴露给 Agent。

---

## 结构化 AI 输出

AI 助手不仅输出文本。前端会解析结构化 fenced blocks，并渲染为原生 UI 组件。

目前支持：

```text
chart       → ECharts 图表
metrics     → KPI 卡片
compare     → 方案/前后对比
checklist   → 行动清单
callout     → 预警 / 建议块
Markdown    → 表格和解释文本
```

示例：

````markdown
```metrics
[
  {"label":"Weekly Net Sales","value":"¥32.5K","change":"+14.2%","trend":"up"},
  {"label":"Loss Ratio","value":"2.1%","change":"-0.8%","trend":"down"}
]
```
````

---

## SSE 流式响应

`POST /api/ai/chat` 返回 `text/event-stream`。LangGraph 使用 `stream_mode="messages"`，生成的 `AIMessageChunk` 会持续转发给浏览器。

```text
用户问题
   │
   ▼
LangGraph Agent
   │
   ├── 可选 Tool Call
   │
   ▼
AIMessageChunk Stream
   │
   ▼
SSE Endpoint
   │
   ▼
浏览器逐步渲染回答
```

这里使用 SSE，是因为生成过程中主要需要服务器单向向浏览器推送内容，并不需要 WebSocket 那种双向实时通信。

---

## 数据弹性与 Demo 模式

公开版可以在没有真实 POS 凭据的情况下沿以下路径降级运行：

```text
L1  内存运行时缓存
 ↓
L2  本地 Parquet 缓存
 ↓
L3  仓库内置的脱敏预热数据
```

真实数据链路仍保留了原运营系统中的可配置缓存 TTL 和配额保护逻辑，避免重复 Dashboard 请求不必要地持续访问外部 POS 数据源。三层缓存都不存在的月份仍需要 POS 凭据，不存在合成数据运行时 fallback。

`python3 data/mock/generate_mock_data.py` 可以生成独立的 SQLite Demo 文件用于离线实验，但 Dashboard 和 Agent 不会把它当作 fallback 读取。

天气数据来自 Open-Meteo，无需 API Key。

---

## 快速开始

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI

python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

启用 AI 对话至少配置：

```env
DEEPSEEK_API_KEY=your_api_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
```

启动：

```bash
python3 web_dashboard_server.py --host 127.0.0.1 --port 8600
```

浏览器打开 `http://127.0.0.1:8600`。

公开 Demo 不强制要求真实 POS 凭据；数据层可以回退到脱敏预热数据和合成 SQLite 数据集。

## 测试

Python 测试覆盖 LangGraph Assistant、真实工具调用循环、两轮 Checkpoint 记忆、分析工具、Dashboard API、缓存、POS Adapter、天气逻辑、HTTP 输入上限、SSE 生命周期和静态路径约束。测试使用占位模型 Key，不会调用真实 LLM：

```bash
pytest -v
```

前端回归测试使用 Node 内置 Test Runner：

```bash
node --test tests/*.test.mjs
```

## 公开版范围

本仓库来自一个私有部署的零售经营系统。真实凭据、客户识别信息、门店私有配置和运营数据均已删除或替换。

## 仓库结构

```text
AI-BI/
├── api/
│   └── index.py                  # 带认证的 Vercel-compatible 入口
├── data/
│   └── mock/                     # 合成 Demo 数据生成器
├── database/                     # 本地 SQLite Demo 数据
├── docs/
│   └── images/                   # 架构图与产品图
├── modules/
│   ├── ai_assistant.py           # LangGraph ReAct Agent 与流式回答
│   ├── analysis_tools.py         # 参数化分析工具
│   ├── dashboard_api.py          # BI 聚合层
│   ├── pospal_live_data.py       # Live/cache/fallback 数据访问
│   ├── pospal_openapi.py         # POS OpenAPI 接入
│   ├── pospal_webapi.py          # POS Web 接入
│   ├── pospal_quota.py           # 配额保护
│   ├── database.py               # SQLite Helper
│   └── weather_api.py            # Open-Meteo 接入
├── prewarmed_cache/              # 脱敏离线预热数据
├── skills/                       # 领域分析脚本与参考逻辑
├── tests/                        # Python + Node.js 测试
├── web_dashboard/                # HTML/CSS/JS Dashboard 与 Artifact Renderer
├── web_dashboard_server.py       # HTTP API 与 SSE Server
├── start_dashboard.sh            # 启动脚本
├── requirements.txt
└── .env.example
```

---

## 项目来源与范围

本仓库由私有实际运营系统抽取而来。复刻的是原系统**当前的后端与部署架构**，不是早期
切片：三个 Agent 工具、六个 API 路由、缓存调度与启动预热、后台 AI 任务队列，以及三种
部署形态（本地进程 / Vercel 函数 / 微信云托管容器）。仓库内置的脱敏月份无需真实 POS
凭据即可运行；超出预热范围的历史月份仍需要 POS 访问权限。AI 助手需要一个
OpenAI-compatible 模型 API Key，默认配置为 DeepSeek。

### 公开版做了哪些改动？

- 删除真实账号凭据、客户识别信息和门店私有数据。
- 将私有运营数据替换为脱敏 Parquet 预热数据。
- 增加独立的合成 SQLite 生成器，用于离线数据形态实验；它不是运行时 fallback。
- 对门店位置（含气象坐标）、财务参数、小程序 AppID、云托管服务名和访问密码做了泛化或占位处理。
- 保留原系统核心 Dashboard、LangGraph 编排、分析工具、缓存调度、POS 接入、云托管鉴权与后台任务架构。
- 增加公开说明、可复现安装步骤和确定性的自动化测试。

### 小程序客户端只保留契约层

`miniprogram/` 是从原系统小程序抽取的**数据与渲染逻辑**（约 1400 行），不是可运行的小程序：WXML 布局与 WXSS 样式（合计 3482 行，占小程序代码的 43%）以及第三方 `ec-canvas` 适配层都没有包含。原因与取舍见 [`miniprogram/README.md`](miniprogram/README.md)。

保留的这部分恰好覆盖了它为什么长成这样：上文三个网关约束，加上身份由网关注入——后者直接决定了 OpenID 白名单鉴权。

### 已知遗留脚本（不在运行时链路）

以下文件是从私有系统抽取时一并保留下来的离线参考脚本。它们不被 `web_dashboard_server.py`、`modules/analysis_tools.py` 或任何测试导入，因此不影响安装与运行：

| 文件 | 无法独立导入的原因 |
| --- | --- |
| `skills/profit_cost/scripts/profit.py`、`roi.py` | 依赖未随快照发布的 `modules/config.py`（`CATEGORY_COST_RATIOS`） |
| `skills/daily_report/scripts/daily_summary.py` | 同上 |
| `skills/visualization/scripts/*.py`（5 个） | 依赖 `plotly`，未列入 `requirements.txt`，属于离线出图参考 |

如果希望这些脚本可以独立执行，需要自行补上分类成本率配置并安装 `plotly`。运行时的成本率参数统一通过 `modules/financial.py` 与 Dashboard 财务面板配置读取。

---

## 公开 Showcase 的范围与限制

AI-BI 是一个**私有已部署运营系统的公开脱敏版本**。这一点很重要：公开仓库展示的是实际使用过的核心架构和工作流模式，但其中的数据集、配置以及运行环境已经为公开展示和可复现性进行了调整。

当前公开版边界包括：

- Agent 从受控的领域工具集合中选择，而不是运行时任意生成分析代码。
- Web UI 在浏览器中持久化会话历史；可选的进程内 `MemorySaver` 只服务服务端自有线程，并不是分布式持久化方案。
- 本地服务使用 Python `ThreadingHTTPServer`，保持轻量，并非完整生产 Web Framework。
- 预热数据用于复现真实数据形态和工作流，但不会暴露私有运营数据；合成 SQLite 生成器是独立离线工具。
- 组织级权限控制、分布式状态、集中式可观测性和横向扩展不属于这个公开 Showcase 的范围。

因此，这个公开仓库重点展示最适合公开检查的部分：**Agent 编排、Grounded Analytics、零售数据工作流、可靠性机制、缓存/降级设计，以及端到端的用户侧 AI 体验。**
