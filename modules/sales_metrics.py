"""Shared sales-line metrics for dashboard and assistant consumers."""

from __future__ import annotations

import math

import pandas as pd

from modules.order_identity import missing_order_ids

SALES_METRIC_COLUMNS = {"revenue": "实收金额", "orders": "流水号", "quantity": "销售数量"}


def summarize_sales(sales: pd.DataFrame) -> tuple[dict[str, int | float | None], dict[str, str]]:
    """Return signed totals and distinct scoped receipts, not counts of lines.

    Empty slices are zero here; the caller must establish whether the report
    is a verified empty source. Missing or invalid fields on a nonempty
    slice make only the corresponding metric unavailable.
    """
    values: dict[str, int | float | None] = {}
    issues: dict[str, str] = {}
    for key, column in SALES_METRIC_COLUMNS.items():
        if sales.empty:
            values[key] = 0
            continue
        if column not in sales:
            values[key] = None
            issues[key] = "missing_column"
            continue
        raw = sales[column]
        if key == "orders":
            if not missing_order_ids(raw).any():
                values[key] = int(raw.nunique())
                continue
        else:
            numeric = pd.to_numeric(raw, errors="coerce")
            if not (numeric.isna() | numeric.isin([math.inf, -math.inf])).any():
                # Keep fractional units and refunds; quantize only money.
                try:
                    total = math.fsum(numeric)
                except OverflowError:
                    pass
                else:
                    values[key] = round(total, 2) if key == "revenue" else total
                    continue
        values[key] = None
        issues[key] = "invalid_values"
    return values, issues
