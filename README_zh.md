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

1. 打开 [localhost:8600](http://127.0.0.1:8600)。可在侧栏切换中英文。
2. 在侧栏把年份选为 **2026**、月份选为 **07 月**，开始和结束日期留空，再点击 **刷新接口数据**。如果数据正在准备中，等一会再点一次。
3. 先到 **经营概览** 看销售和订单趋势，再到 **商品分析** 看哪些商品卖得好。样本没有报损记录，因此部分面板会是空的。

页面默认查询**本月**，但样本里有销售记录的是 **2026 年 6、7、8 月**，其中 7 月最完整。首次打开提示没有数据并不代表启动失败，也可以[直接打开 7 月的接口结果](http://127.0.0.1:8600/api/dashboard?year=2026&month=7)确认。用 **Ctrl+C** 停止本地服务。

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
