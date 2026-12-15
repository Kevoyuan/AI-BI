# AI-BI

[简体中文](README_zh.md)

**A retail dashboard for answering “How did the store do, and what should I look at next?”** See sales, best-selling products, write-offs and stored-value card activity in one browser tab. An optional AI assistant lets you ask follow-up questions about those numbers.

**Try it with the included sample data. No store account, API key, or database setup is needed for the dashboard.**

## Try the dashboard

You need Git and Python (CI uses Python 3.11). In a macOS or Linux terminal:

```bash
git clone https://github.com/Kevoyuan/AI-BI.git
cd AI-BI
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python web_dashboard_server.py --host 127.0.0.1 --port 8600 --no-prewarm
```

On Windows PowerShell, use `py -3.11 -m venv .venv` and `.\.venv\Scripts\Activate.ps1` for the two environment commands. The other steps are the same.

1. Open [localhost:8600](http://127.0.0.1:8600). Choose **EN** in the sidebar if you want English labels.
2. In the sidebar, select **2026** and **July**, leave the custom dates blank, then click **Refresh API data** (`刷新接口数据`). If the first request is still preparing the data, wait a moment and click again.
3. Start with **Overview** for sales and order trends, then open **Products** to see what sold. Some tabs, including write-offs, are empty in the sample.

The initial view asks for the **current month**, which may not have sample data. The bundled sample contains sales for **June, July, and August 2026**; July is the most complete example. For a direct check, [open the July dashboard API response](http://127.0.0.1:8600/api/dashboard?year=2026&month=7). Stop the local server with **Ctrl+C**.

## Ask the AI assistant (optional)

Create a `.env` file in the repo root with `DEEPSEEK_API_KEY` set to your real key. If your OpenAI-compatible provider needs a different endpoint or model ID, set `DEEPSEEK_BASE_URL` and `DEEPSEEK_MODEL` too. See [the configuration example](.env.example). Restart the server, load a sample month, and open **AI Assistant** (`AI 助手`).

Try asking:

- “What were my best-selling products in the selected month?”
- “Which hours were busiest, and what did the average order look like?”
- “Which product categories contributed the most revenue?”

The model picks which reports or analysis tools to use. Python calculates the numbers, and the assistant explains them, sometimes with a chart or table. It does not execute model-written code.

AI requests go to the model provider you configure and may incur costs. Use the sample data for a first run. Before connecting a real store or enabling AI on store data, read the [security and data-handling notes](docs/security.md), and never commit `.env`.

## Where the data comes from

- **Sample data:** sanitized retail snapshots are bundled in [`prewarmed_cache/`](prewarmed_cache/pospal-months). An unbundled month needs a local cache or credentials for the connected store.
- **Your store:** the live dashboard integration is for **PosPal**. Set `POSPAL_USER` and `POSPAL_PASSWORD` in your local `.env`; see [the data pipeline](docs/data-pipeline.md). The [synthetic SQLite generator](data/mock/generate_mock_data.py) is a separate example, not a way to load custom data into the dashboard.

## For developers

AI-BI is a public showcase adapted from a privately deployed retail system. The browser dashboard uses a Python API; chat is orchestrated with LangGraph and a fixed set of retail analysis tools. Cached reports keep the UI responsive while data refreshes. The browser streams chat responses; the WeChat client example polls for a completed background job instead.

[![Architecture overview: the same reports feed the dashboard and the optional AI assistant.](docs/images/system_architecture.svg)](docs/images/system_architecture.svg)

- [Architecture and deployment options](docs/architecture.md) · [Why the system works this way](docs/decisions.md)
- [Dashboard](docs/WEB_DASHBOARD.md) · [AI assistant](docs/agent-system.md) · [Data pipeline](docs/data-pipeline.md)
- [WeChat integration reference](miniprogram/README.md): a client example, not a complete runnable mini program. The Vercel entry supports the dashboard, not AI chat.

Run the same checks as CI (Node.js 22 for the frontend tests):

```bash
python -m pytest -q
node --test tests/*.test.mjs tests/*.test.js
```
