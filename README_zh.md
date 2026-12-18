# AI-BI

[English](README.md)

**一个帮你看懂门店经营数据的网页看板。** 收银数据汇总后，可以查看销售趋势、畅销商品、报损和储值卡情况。打开可选的 AI 助手，还能继续追问这些数字。

**仓库自带样本数据。体验看板不需要门店账号、API Key，也不用建数据库。**

## 先试试看板

准备 Git 和 Python（CI 使用 3.11）。在 macOS 或 Linux 终端运行：

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python web_dashboard_server.py --host 127.0.0.1 --port 8600 --no-prewarm
```

如果用 Windows PowerShell，把创建和激活环境两行换成 `py -3.11 -m venv .venv` 和 `.\.venv\Scripts\Activate.ps1`，其他步骤不变。

1. [直接打开 7 月样本](http://127.0.0.1:8600/?demo=1)，或在首页点击 **试用脱敏样本**。
2. 在 **实收变化诊断** 中看订单量和客单价各贡献多少。展开 **核对日期和算法**，可以复核两段日期、原始指标和计算口径。
3. 可在侧栏切换中英文。用 **Ctrl+C** 停止本地服务。

演示只读取内置的 2026 年 7 月样本和公开示例成本参数，不使用本机门店缓存，也不连接模型。样本报损缺乏核验时显示未核验，不显示为零。[样本接口](http://127.0.0.1:8600/api/dashboard/sample) 会返回看板和对比使用的数据快照 ID。

## 用 AI 问数据（可选）

在仓库根目录新建 `.env`，设置真实的 `DEEPSEEK_API_KEY`。如果你用的是其他 OpenAI 兼容服务，按需设置 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`，参考[配置示例](.env.example)。重启服务，载入样本月份，再打开 **AI 助手**。

可以试着问：

- 「这个月卖得最好的商品有哪些？」
- 「哪个时段订单最多？平均客单价怎么样？」
- 「哪些商品类别贡献了最多收入？」

模型负责选择要看的报表或分析工具，Python 负责计算，助手负责解释，必要时可以配图表。项目不会执行模型临时生成的代码。

启用 AI 后，请求会发给你配置的模型服务商，可能产生费用。建议先用样本试跑；接入门店或让 AI 分析真实数据前，先看[安全和数据处理说明](docs/security.md)，不要提交 `.env`。

## 数据从哪来

- **体验看板：** 仓库附带[脱敏的收银数据快照](prewarmed_cache/pospal-months)。查询其他月份需要已有的本地缓存或门店凭据。
- **接入门店：** 实时看板对接**银豹（PosPal）**。在本地 `.env` 设置 `POSPAL_USER` 和 `POSPAL_PASSWORD`，详见[数据链路](docs/data-pipeline.md)。[模拟 SQLite 生成器](data/mock/generate_mock_data.py)是独立示例，不是看板导入数据的入口。

## 开发者入口

[离线零售评测](evals/README.md)包含 15 个数据与确定性诊断用例，可用 `python -m evals.retail` 复跑。这不是模型跑分。

这是从一套实际部署过的门店系统整理出的公开版本。浏览器看板由 Python API 提供数据；AI 助手用 LangGraph 调用预定义的分析工具。报表刷新时可以先返回已有缓存；浏览器能流式显示回答，微信客户端示例改为提交后台任务后轮询结果。

[![架构概览：看板和可选的 AI 助手共用一套收银数据。](docs/images/system_architecture.svg)](docs/images/system_architecture.svg)

- [架构与部署](docs/architecture.md) · [设计取舍](docs/decisions.md)
- [网页看板](docs/WEB_DASHBOARD.md) · [AI 助手](docs/agent-system.md) · [数据链路](docs/data-pipeline.md)
- [微信集成参考](miniprogram/README.md)不是完整可运行的小程序。Vercel 入口只提供看板，不包含 AI 聊天。

本地可运行与 CI 相同的检查（前端测试使用 Node.js 22）：

```bash
python -m pytest -q
node --test tests/*.test.mjs tests/*.test.js
```
