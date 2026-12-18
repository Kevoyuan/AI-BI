"""One strict date-specification contract for all AI dashboard/analysis tools."""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from modules.dashboard_api import DashboardQuery


_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_MONTH = r"([0-9]{4})[-/年]([0-9]{1,2})月?"
_SEPARATOR = r"\s*(?:~|至|到|,|to|→|-)\s*"
_PRESETS = {
    "today": "today",
    "yesterday": "yesterday",
    "before_yesterday": "before_yesterday",
    "day_before_yesterday": "before_yesterday",
    "beforeYesterday": "before_yesterday",
    "week": "week",
    "last_week": "last_week",
    "lastWeek": "last_week",
    "month": "month",
    "last_month": "last_month",
    "lastMonth": "last_month",
}


class DateSpecError(ValueError):
    """The supplied date specification is invalid; do not query a different date."""


def date_spec_error(tool: str, error: DateSpecError) -> dict[str, Any]:
    """Stable tool response; callers can ask for precise dates instead of retrying another window."""
    return {"tool": tool, "ok": False, "code": "invalid_date_spec", "error": str(error)}


def _invalid(reason: str) -> DateSpecError:
    return DateSpecError(f"日期范围无效：{reason}。请用 YYYY-MM、YYYY-MM-DD 或完整的起止日期。")


def _day(value: Any) -> date:
    if not isinstance(value, str) or re.fullmatch(_DAY, value.strip()) is None:
        raise _invalid("起止日期必须为 YYYY-MM-DD")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise _invalid("日期不存在") from exc


def _month_start(year: Any, month: Any) -> date:
    if any(
        type(value) is not int and not (isinstance(value, str) and re.fullmatch(r"[0-9]+", value))
        for value in (year, month)
    ):
        raise _invalid("年份与月份必须为整数")
    try:
        return date(int(year), int(month), 1)
    except ValueError as exc:
        raise _invalid("年份或月份不存在") from exc


def month_end(first: date) -> date:
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def parse_date_query(spec: Any, *, today: date | None = None) -> DashboardQuery:
    """Parse explicit dates without silent fallback or swapping start/end.

    None alone means no requested date. A calendar month string covers its
    whole month; the relative 'month' preset means month-to-date in store time.
    """
    from modules.dashboard_api import DashboardQuery
    from modules.pospal_live_data import store_today

    today = today if today is not None else store_today()

    def month_query(first: date) -> DashboardQuery:
        return DashboardQuery(first.year, first.month)

    def range_query(start: date, end: date) -> DashboardQuery:
        if start > end:
            raise _invalid("开始日期不能晚于结束日期")
        return DashboardQuery(start.year, start.month, start.isoformat(), end.isoformat())

    def preset_query(value: Any) -> DashboardQuery:
        preset = _PRESETS.get(value) if isinstance(value, str) else None
        if preset == "today":
            return range_query(today, today)
        if preset in ("yesterday", "before_yesterday"):
            target = today - timedelta(days=1 if preset == "yesterday" else 2)
            return range_query(target, target)
        if preset in ("week", "last_week"):
            monday = today - timedelta(days=today.weekday() + (7 if preset == "last_week" else 0))
            return range_query(monday, monday + timedelta(days=6))
        if preset == "month":
            return range_query(today.replace(day=1), today)
        if preset == "last_month":
            return month_query((today.replace(day=1) - timedelta(days=1)).replace(day=1))
        raise _invalid("不支持此日期预设")

    if spec is None:
        return month_query(today)
    if isinstance(spec, DashboardQuery):
        # Trusted dashboard objects can have a selector month different from
        # their actual bounds (e.g. the prior day at a month boundary).
        if spec.date_from is not None or spec.date_to is not None:
            return range_query(_day(spec.date_from), _day(spec.date_to))
        return month_query(_month_start(spec.year, spec.month))
    if isinstance(spec, str):
        value = spec.strip()
        if value in _PRESETS:
            return preset_query(value)
        if match := re.fullmatch(rf"({_DAY}){_SEPARATOR}({_DAY})", value):
            return range_query(_day(match[1]), _day(match[2]))
        if re.fullmatch(_DAY, value):
            target = _day(value)
            return range_query(target, target)
        if match := re.fullmatch(rf"{_MONTH}{_SEPARATOR}{_MONTH}", value):
            return range_query(_month_start(match[1], match[2]), month_end(_month_start(match[3], match[4])))
        if match := re.fullmatch(_MONTH, value):
            return month_query(_month_start(match[1], match[2]))
        if match := re.fullmatch(r"([0-9]{1,2})月", value):
            return month_query(_month_start(today.year, match[1]))
        raise _invalid("无法识别日期")
    if isinstance(spec, dict):
        if not spec or set(spec) - {"preset", "year", "month", "date_from", "date_to"}:
            raise _invalid("日期对象为空或含有不支持的字段")
        if "preset" in spec:
            if len(spec) != 1:
                raise _invalid("不能将日期预设和具体日期混用")
            return preset_query(spec["preset"])
        first = None
        if "year" in spec or "month" in spec:
            if "year" not in spec or "month" not in spec:
                raise _invalid("请同时指定年份和月份")
            first = _month_start(spec["year"], spec["month"])
        if "date_from" in spec or "date_to" in spec:
            if "date_from" not in spec or "date_to" not in spec:
                raise _invalid("请同时指定开始和结束日期")
            start = _day(spec["date_from"])
            end = _day(spec["date_to"])
            if first is not None and first != start.replace(day=1):
                raise _invalid("年份与月份必须和区间开始日期一致")
            return range_query(start, end)
        if first is not None:
            return month_query(first)
    raise _invalid("无法识别日期")
