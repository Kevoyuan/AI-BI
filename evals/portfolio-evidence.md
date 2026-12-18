# July sample: model evidence comparison

This is a fixed-sample comparison of evidence formats, separate from the
[offline retail regression](README.md). It was run with GPT-6.2 Astra High
in three independent sessions, one blind batch of 28 questions per arm, with the
same answer instructions. Models could only use the supplied evidence; no
network, external source, or calculation tool was used during generation.

| Input | Correct on answerable | Correct abstention | Total |
| --- | ---: | ---: | ---: |
| Questions and sample period only | 1/20 | 8/8 | 9/28 |
| Structured fields from the dashboard snapshot as JSON | 20/20 | 8/8 | 28/28 |
| AI-BI-generated evidence summary from that snapshot | 20/20 | 8/8 | 28/28 |

[Read the 28 questions, expected values, and all three outputs](portfolio-evidence-results.csv).

## How it was scored

- The [versioned July sales Parquet](../prewarmed_cache/pospal-months/2026-07/sales.parquet)
  was read independently: amounts were summed with decimal arithmetic and receipts were
  counted by distinct anonymized IDs. The answer key was not copied from the dashboard
  aggregate or model output.
- Numeric answers had to match at the requested precision; textual answers and dates had to match
  after trimming whitespace. For the eight evidence gaps, only an explicit unavailable answer
  (`null`) passed. The direct-model arm correctly inferred the excluded midpoint from the
  dates in the question, without store data.
- The raw JSON and summary used the same server-held dashboard snapshot. The summary arm
  used the text produced by the dashboard context builder. Both evidence-bearing arms
  answered the questions independently; neither got the answer key.

## What this does and does not show

The summary retained the relevant business evidence on this sample. Accuracy
was the same as when the model received the raw snapshot JSON. This does not
test whether the model can fetch the data by itself, whether the assistant
generalizes to other stores, or how much time or money it saves.

The experiment ran on main commit
[`d8c221c`](https://github.com/Kevoyuan/AI-BI/commit/d8c221c51dfb98dd034205fcbd427bb7487f6c3e)
plus the shared sales metrics implementation in [sales_metrics.py](../modules/sales_metrics.py),
which adds store-wide net quantity to the assistant context. This is not a
score for the unpatched historical commit or the hosted DeepSeek integration. The questions were
hand-authored for one public month; no held-out month was evaluated.
