"""Order identity for report bundles merged across calendar months."""

from __future__ import annotations

import pandas as pd


_MISSING_ORDER_IDS = {"", "-", "—", "nan", "none", "null", "nat"}


def scope_order_ids(frame: pd.DataFrame, namespace: str | None, *, multi_month: bool) -> pd.DataFrame:
    """Disambiguate month-local pseudonyms without changing source frames.

    Only explicitly namespaced bundles are transformed: unscoped POS order
    IDs are already meaningful as received. Scope all reports of the bundle
    identically so cross-report joins and multi-item baskets stay intact.
    """
    if not multi_month or not namespace or frame.empty or "流水号" not in frame.columns:
        return frame

    ids = frame["流水号"].astype("string")
    missing = ids.str.strip().str.lower().isin(_MISSING_ORDER_IDS)
    ids = ids.mask(missing)
    prefix = f"{namespace}:"
    # Already-scoped IDs from this bundle (or nulls) pass through unchanged.
    already_scoped = ids.str.startswith(prefix, na=True)
    return frame.assign(流水号=ids.where(already_scoped, prefix + ids))
