# AI-BI

[简体中文](README_zh.md) · [Run the demo](#run-the-demo) · [How it works](#how-it-works)

**See your store’s sales, orders, and top products in one place.** Use the dashboard to see what changed, then ask the optional AI assistant about the numbers. The demo comes with anonymized retail data.

![AI-BI dashboard with July sales, orders, and a breakdown of the change in net sales](docs/images/july-sample-en.webp)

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

**Optional: ask the AI.** Set `DEEPSEEK_API_KEY` in a local `.env` ([example](.env.example)), restart the server, and open **AI Assistant**. Try “Which product sold the most by net sales in July?” The question and relevant data go to your model provider, which may charge for use. Never commit `.env`.

## How it works

```mermaid
flowchart TD
    A["PosPal reports or sample data"] --> B["Calculate sales, orders, and product metrics"]
    B --> C["Dashboard: charts and sales changes"]
    B --> D["AI assistant: answers from the data"]
    E["Your question"] --> D
```

The dashboard and assistant use the same definitions for key metrics. If a number can’t be verified from the data, it isn’t treated as zero. The demo does not query live store data.

## More details

**Built with:** Python, pandas and Parquet for data, ECharts for charts, and LangGraph for chat.

- [Connect your store or deploy AI-BI](docs/architecture.md) · [Data and metric definitions](docs/data-pipeline.md) · [AI assistant](docs/agent-system.md) · [Data handling](docs/security.md)
- [28-question comparison and individual results](evals/portfolio-evidence.md) · [Run the automated checks](evals/README.md)

<details>
<summary>What the 28-question comparison showed</summary>

On the anonymized July sample, GPT-6.2 Astra High scored 9/28 without store data and 28/28 with either the raw dashboard snapshot or the AI-BI summary. The summary preserved the evidence needed for these questions; it did not beat the raw snapshot. This was not an end-to-end DeepSeek test.

</details>
