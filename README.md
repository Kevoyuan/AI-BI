# AI-BI

[简体中文](README_zh.md) · [Run the demo](#run-the-demo) · [Evaluation](#what-was-measured)

**A retail analytics dashboard and an AI assistant that answers from store data.**

See how the store performed, check what moved sales, and ask follow-up questions about the numbers. AI-BI was adapted from a privately deployed retail workflow. The public demo uses bundled, anonymized data.

![AI-BI's English retail dashboard showing the July sample and a breakdown of the change in net sales](docs/images/july-sample-en.webp)

## Start with one question

> **Why did net sales change in July?**

In the [bundled July sample](prewarmed_cache/pospal-months/2026-07), net sales were **¥205,391.41 across 7,109 distinct receipts**. Compare July 1–15 with July 17–31 and net sales rose **¥13,362.70**. The dashboard attributes **¥12,604.58** of that change to order count and **¥758.12** to average order value. Expand the calculation to verify the two periods. July 16 is excluded to keep them the same length, not because sales were zero.

This is an arithmetic breakdown, not a claim that a promotion or other event caused the change.

## Run the demo

**No store account, database setup, or model key is needed to explore the sample dashboard.** You need Git and Python 3.11 (the version used by CI).

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python web_dashboard_server.py --host 127.0.0.1 --port 8600 --no-prewarm
```

Open [the July sample](http://127.0.0.1:8600/?demo=1) and look for **What moved net sales?** You can switch between English and Chinese in the sidebar. Stop the server with **Ctrl+C**.

<details>
<summary>Windows PowerShell</summary>

Use `py -3.11 -m venv .venv` and `.\.venv\Scripts\Activate.ps1` for the two environment commands. The other steps are the same.

</details>

**Optional: turn on chat.** Create a local `.env` with `DEEPSEEK_API_KEY`; see [the configuration example](.env.example) for an OpenAI-compatible endpoint or different model. Restart the server, return to the sample dashboard and open **AI Assistant**. Try “What were net sales and order count on July 16?” or “Which product led by net sales, and how many receipts included it?” Chat sends the question and relevant context to the configured provider and can incur charges. Never commit `.env`.

## What was measured

| Test on public, anonymized fixtures | Result |
| --- | --- |
| [Deterministic data and diagnosis checks](evals/README.md) | 15 of 15 passed; no model required |
| [28-question evidence comparison](evals/portfolio-evidence.md): direct model, no store data | 1/20 answerable questions correct · 8/8 correctly declined |
| Same model, raw dashboard snapshot JSON | 20/20 correct · 8/8 correctly declined |
| Same model, AI-BI's generated evidence summary | 20/20 correct · 8/8 correctly declined |

The exploratory model comparison used **GPT-6.2 Astra High** and the **July sample**. It shows that the summary preserved the evidence needed to answer the questions. It **did not outperform raw snapshot JSON** on this set. This experiment used the shared-metrics implementation on top of the referenced historical commit; it is **not** an end-to-end DeepSeek score or a claim about accuracy on other stores. [See the method and per-question results](evals/portfolio-evidence.md).

## How it works

![Architecture: POS and bundled reports feed a Python dashboard and a LangGraph assistant](docs/images/system_architecture.svg)

- **Python calculates; the model explains.** PosPal reports and Parquet snapshots feed the dashboard. The assistant reads the selected dashboard snapshot and can use a fixed set of Python tools for live-store analysis. It does not execute model-written code.
- **Missing is not zero.** Source checks distinguish unavailable inputs from verified zero activity. For example, an unverified write-off report stays unavailable; estimated margins are not presented as audited profit.
- **The sample stays on the sample.** Demo chats are pinned to the selected snapshot and cannot call live POS or weather tools. The browser streams answers; the WeChat client example submits a background job and polls for the result.

**Stack:** Python, pandas, PyArrow/Parquet, LangGraph/LangChain, ECharts, browser JavaScript, and a lightweight Python HTTP/SSE server.

## Go deeper

[Data pipeline and metric definitions](docs/data-pipeline.md) · [AI assistant](docs/agent-system.md) · [Architecture and deployment](docs/architecture.md) · [Security and data handling](docs/security.md)

Live store data requires your own PosPal credentials. The Vercel entry supports the dashboard only; full chat needs the Python server or the [container deployment](docs/architecture.md). The [WeChat client](miniprogram/README.md) is an integration example, not a complete mini program.

```bash
python -m evals.retail
python -m pytest -q
node --test tests/*.test.mjs tests/*.test.js
```
