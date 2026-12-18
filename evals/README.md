# AI-BI offline retail regression

Run from the repository root in the project virtual environment:

```sh
python -m evals.retail
python -m evals.retail --stage dashboard
python -m evals.retail --stage diagnosis
```

The runner writes a JSON report to stdout and exits 1 if a case fails. The
pytest suite also runs the cases. No store credentials, network calls or model
access are needed. Logs, if any, go to stderr.

The dashboard stage builds real payloads from temporary, synthetic Excel
exports or the repository's bundled public snapshots, not from pre-written
dashboard responses. Date cutoffs are pinned to an explicit store calendar
date. The diagnosis stage tests the deterministic comparison function with
structured period data. Case notes in [retail_cases.json](retail_cases.json)
give the arithmetic for the synthetic oracles. The bundled oracles were
calculated separately by summing decimal line amounts in Parquet and counting
unique anonymized ticket IDs within each report month; they were not copied
from an API response. The refund fixture counts refund receipts by their
source transaction ID; it does not assert universal POS accounting rules.

This is **conformance on fixed fixtures**, not a live model's routing, wording
or generalization benchmark, a revenue estimate for a real store, or an HTTP
latency benchmark. HTTP snapshot behavior has separate integration tests.

To compare prepared structured predictions, run
`python -m evals.retail --stage diagnosis --predictions predictions.json`.
Provide `{"cases":{"fixture_id": {"status":"…","comparison":{…},…}}}`, keyed by
the diagnosis fixture IDs with the same response shape as the diagnosis
function. The scorer checks dates, expected metric fields, driver
reconciliation and unavailable behavior. Missing cases count as failures;
extra IDs are rejected. The runner does not generate predictions or parse
natural-language answers.
