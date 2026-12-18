# AI-BI

[English](README.md) · [运行演示](#运行演示) · [查看评测](#评测结果)

**一套用收银数据回答门店经营问题的看板和 AI 助手。**

先看销售、商品和订单，再追问数字背后的变化。项目源于实际部署过的门店运营流程，公开版本自带脱敏样本。

![AI-BI 中文看板实拍，展示七月样本与实收变化分解](docs/images/july-sample-zh.webp)

## 先看一个真实业务问题

> **七月实收为什么变了？**

[七月脱敏样本](prewarmed_cache/pospal-months/2026-07)共 **¥205,391.41 实收、7,109 笔去重订单**。对比 **7 月 1–15 日**和 **7 月 17–31 日**，后半段实收多了 **¥13,362.70**，其中 **¥12,604.58** 对应订单量变化，**¥758.12** 对应客单价变化。在看板可以展开核对两段日期和算法。7 月 16 日只是为了让两段等长而排除，不是没有销售。

这是对数据变化的算术分解，不能据此认定促销或其他事件造成了增长。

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

**可选：启用 AI 助手。** 在本地 `.env` 配置 `DEEPSEEK_API_KEY`；其他 OpenAI 兼容接口和模型见[配置示例](.env.example)。重启服务，回到样本看板，再打开 **AI 助手**。可以问「7 月 16 日的实收和订单数是多少？」或「实收第一的商品是什么，涉及多少笔订单？」启用聊天后，问题和相关上下文会发给你配置的模型服务商，可能产生费用。不要提交 `.env`。

## 评测结果

| 公开脱敏样本上的测试 | 结果 |
| --- | --- |
| [确定性数据与诊断回归](evals/README.md) | 15/15 通过，不调用模型 |
| [28 题证据对照](evals/portfolio-evidence.md)：直接问模型，不给门店数据 | 有答案题 1/20 答对；无证据题 8/8 正确拒答 |
| 同一模型，提供看板原始快照 JSON | 20/20 答对；8/8 正确拒答 |
| 同一模型，提供 AI-BI 生成的证据摘要 | 20/20 答对；8/8 正确拒答 |

对照使用 **GPT‑6.2 Astra High** 和**七月脱敏样本**。它证明摘要保留了本组题需要的证据，**没有证明摘要比原始 JSON 更准**。实验基于指定历史提交及本仓库的统一指标实现，**不是 DeepSeek 端到端跑分**，也不代表对其他门店的准确率。[查看方法与逐题结果](evals/portfolio-evidence.md)。

## 系统怎么工作

![架构图：收银报表和内置数据同时为 Python 看板与 LangGraph 助手提供数据](docs/images/system_architecture.svg)

- **Python 算数，模型解释。** 银豹报表和 Parquet 快照为看板提供数据。助手读选中的快照；查真实门店数据时，可调用预定义的 Python 工具，不执行模型临时生成的代码。
- **缺数据不等于零。** 看板会区分未核验和确认没有业务发生。未核验的报损不会显示为零，估算毛利也不是实际成本核算。
- **样本不碰真实数据。** 样本对话固定在当前快照，不调用真实银豹或天气工具。浏览器流式显示答案；微信参考客户端则提交后台任务，再轮询结果。

**技术栈：** Python、pandas、PyArrow/Parquet、LangGraph/LangChain、ECharts、原生 JavaScript，以及 Python HTTP/SSE 服务。

## 深入看实现

[数据链路与指标口径](docs/data-pipeline.md) · [AI 助手](docs/agent-system.md) · [架构与部署](docs/architecture.md) · [安全和数据处理](docs/security.md)

接入真实门店需要自己的银豹账号。Vercel 入口只提供看板；完整聊天需要 Python 服务或[容器部署](docs/architecture.md)。[微信客户端](miniprogram/README.md)是集成参考，不是完整可用的小程序。

```bash
python -m evals.retail
python -m pytest -q
node --test tests/*.test.mjs tests/*.test.js
```
