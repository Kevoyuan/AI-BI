# AI-BI

[English](README.md) · [运行演示](#运行演示) · [系统结构图](#系统结构图)

**一个看板，看清门店销售、订单和热卖商品。** 先看经营数字怎么变，再用可选的 AI 助手追问。演示自带脱敏门店数据，不用先接自己的收银系统。

![AI-BI 中文看板：七月销售、订单与实收变化](docs/images/july-sample-zh.webp)

## 运行演示

**看样本不需要门店账号、API Key 或额外数据库。** 准备 Git 和 Python 3.11（CI 使用的版本）。

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python web_dashboard_server.py --host 127.0.0.1 --port 8600 --no-prewarm
```

打开[七月样本](http://127.0.0.1:8600/?demo=1)，找到 **实收变化诊断**。侧栏可切换中英文，按 **Ctrl+C** 停止服务。

<details>
<summary>Windows PowerShell</summary>

用 `py -3.11 -m venv .venv` 和 `.\.venv\Scripts\Activate.ps1` 替换创建和激活环境两行，其他步骤不变。

</details>

**可选：打开 AI 助手。** 在本地 `.env` 里填 `DEEPSEEK_API_KEY`（[配置示例](.env.example)），重启后点 **AI 助手**。试问「七月实收最高的是哪个商品？」问题和相关数据会发给你配置的模型服务商，可能产生费用。不要提交 `.env`。

## 系统结构图

```mermaid
flowchart TD
    A["银豹收银报表或内置样本"] --> B["计算实收、订单和商品指标"]
    B --> C["经营看板：看图表和销售变化"]
    B --> D["AI 助手：根据数据回答"]
    E["你输入的问题"] --> D
```

看板和 AI 按同一套规则算关键指标。数据缺失就标为不可用，不当成零。演示不会查询真实门店数据。

## 更多资料

**技术栈：** Python、pandas 和 Parquet 处理数据，ECharts 画图，LangGraph 驱动对话。

- [接入门店与部署](docs/architecture.md) · [数据和指标怎么算](docs/data-pipeline.md) · [AI 助手](docs/agent-system.md) · [数据安全](docs/security.md)
- [28 题对照与逐题结果](evals/portfolio-evidence.md) · [运行自动检查](evals/README.md)

<details>
<summary>28 题对照说明了什么？</summary>

在七月脱敏样本上，GPT-6.2 Astra High 不看门店数据时得 9/28；给它看板快照或 AI-BI 生成的摘要，都得 28/28。摘要保留了答题所需的数据，但没有比原始快照更准。这不是 DeepSeek 的端到端测试。

</details>
