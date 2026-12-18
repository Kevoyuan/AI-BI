"""Model-free, symmetric decomposition of comparable periods' net receipts."""
from datetime import date
from fractions import Fraction


_METRICS = ("revenue", "orders", "avgTicket")
_SIDES = ("baseline", "current")


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        # Keep decimal money exact (including signed refunds).
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None


def _rounded(value, decimals=2):
    if value is None:
        return None
    scale = 10 ** decimals
    units = abs(value * scale) + Fraction(1, 2)
    return ((-1 if value < 0 else 1) * int(units)) / scale


def _comparison_valid(comparison):
    try:
        a, b, c, d = [
            date.fromisoformat(comparison[side][field])
            for side in _SIDES for field in ("dateFrom", "dateTo")
        ]
        return a <= b < c <= d and b - a == d - c
    except (TypeError, ValueError, KeyError):
        return False


def diagnose_revenue_change(comparison, metrics, *, currency="CNY", reason=None):
    """Use shared period totals; this decomposition describes, not proves, causes.

    Displayed revenue is rounded to cents before building the accounting
    identity. AvgTicket is computed from totals, never from pre-rounded or
    daily averages. Widths, coverage and source quality come from the caller.
    """
    sides = {}
    provided = metrics or {}
    for side in _SIDES:
        observed = provided.get(side) or {}
        revenue = _number(observed.get("revenue"))
        if revenue is not None:
            revenue = _number(_rounded(revenue))
        orders = _number(observed.get("orders"))
        if orders is not None and (orders < 0 or orders.denominator != 1):
            orders = None
        ticket = revenue / orders if revenue is not None and orders else None
        sides[side] = {"revenue": revenue, "orders": orders, "avgTicket": ticket}

    baseline, current = (sides[side] for side in _SIDES)
    delta = {key: (current[key] - baseline[key])
             if current[key] is not None and baseline[key] is not None else None
             for key in _METRICS}

    def public(values):
        return {
            key: (int(value) if key == "orders" and value is not None else _rounded(value))
            for key, value in values.items()
        }

    result = {
        "status": "unavailable",
        "comparison": comparison or {side: {"dateFrom": None, "dateTo": None} for side in _SIDES},
        "metrics": {side: public(sides[side]) for side in _SIDES},
        "change": public(delta),
        "drivers": {"orders": None, "avgTicket": None, "primary": None},
        "currency": currency,
    }
    if reason is None and not _comparison_valid(comparison):
        reason = "invalid_comparison"
    if reason is None and any(side["orders"] == 0 for side in (baseline, current)):
        reason = "no_orders"
    if reason is None and any(value is None for value in delta.values()):
        reason = "missing_metric"
    if reason is not None:
        return {**result, "reason": reason}

    impact = {
        "orders": delta["orders"] * (baseline["avgTicket"] + current["avgTicket"]) / 2,
        "avgTicket": delta["avgTicket"] * (baseline["orders"] + current["orders"]) / 2,
    }
    order_magnitude, ticket_magnitude = abs(impact["orders"]), abs(impact["avgTicket"])
    dominant = "orders" if order_magnitude >= ticket_magnitude else "avgTicket"
    primary = "balanced" if abs(order_magnitude - ticket_magnitude) <= Fraction(1, 100) else dominant
    other = "avgTicket" if dominant == "orders" else "orders"
    other_rounded = _rounded(impact[other])
    # Assign the rounding residual to the larger contribution (orders wins
    # exact ties). This guarantees the displayed driver sum matches revenue.
    result["drivers"] = {
        other: other_rounded,
        dominant: _rounded(delta["revenue"] - _number(other_rounded)),
        "primary": primary,
    }
    result["status"] = "ready"
    return result
