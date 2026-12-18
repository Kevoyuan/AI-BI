"""Fixed-answer retail data/diagnosis regression runner (offline, no model)."""

from __future__ import annotations

import argparse
import json
import math
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("retail_cases.json")


def load_cases() -> list[dict[str, Any]]:
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    cases = data["cases"]
    if data["schemaVersion"] != 1 or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Invalid fixture version or duplicate case ID")
    return cases


def comparison(dates: list[str]) -> dict[str, Any]:
    a, b, c, d = dates
    return {
        "baseline": {"dateFrom": a, "dateTo": b},
        "current": {"dateFrom": c, "dateTo": d},
    }


def _write_report_fixture(directory: Path, case: dict[str, Any]) -> None:
    import pandas as pd

    sales = case["sales"]
    if sales is not None:
        columns = ["销售时间", "流水号", "实收金额", "商品分类", "商品名称", "商品总价", "销售数量"]
        rows = [[day + " 12:00", identity, amount, "面包", "样本商品", 20, 1] for day, identity, amount in sales]
        pd.DataFrame(rows, columns=columns).to_excel(directory / "商品销售流水.xlsx", index=False)
    loss = case["loss"]
    if loss is not None:
        loss_path = directory / "商品报损记录.xls"
        if loss == "unreadable":
            loss_path.write_bytes(b"fixture is not a workbook")
        else:
            columns = ["序号", "审核时间", "报损金额"]
            rows = [[i, day, value] for i, (day, value) in enumerate(loss, 1)]
            workbook = directory / "loss.xlsx"
            pd.DataFrame(rows, columns=columns).to_excel(workbook, index=False)
            workbook.replace(loss_path)


def run_dashboard(case: dict[str, Any]) -> dict[str, Any]:
    from modules.dashboard_api import DashboardQuery, _concat_live_data, build_dashboard_payload
    from modules.pospal_live_data import _load_disk_cache, load_report_directory

    today = date.fromisoformat(case.get("today", "2026-09-01"))
    with TemporaryDirectory(prefix="ai-bi-eval-") as directory:
        path = Path(directory)
        if case["source"] == "bundled":
            with patch("modules.pospal_live_data.PROJECT_ROOT", ROOT), patch("modules.pospal_live_data.REPORT_CACHE_DIR", path):
                # Disk only: unlike fetch_live_pospal_data, this can never fall through to PosPal.
                entries = [_load_disk_cache(2026, month) for month in case["months"]]
            if any(entry is None for entry in entries):
                raise ValueError("Bundled Parquet fixture missing")
            bundles = [entry[1] for entry in entries]
            live = bundles[0] if len(bundles) == 1 else _concat_live_data(bundles)
        else:
            _write_report_fixture(path, case)
            live = load_report_directory(path)
        # Fix the store cutoff and finance parameters. The pure payload builder performs no weather API reads.
        with patch("modules.dashboard_api.store_today", return_value=today), patch(
            "modules.dashboard_api._load_financial_parameters",
            return_value={"固定支出": 5000.0, "原料成本比": 0.4, "运营管理": 0.0438},
        ):
            return build_dashboard_payload(live, DashboardQuery(*case["query"]))


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    if case["stage"] == "dashboard":
        return run_dashboard(case)
    from modules.revenue_diagnosis import diagnose_revenue_change

    return diagnose_revenue_change(comparison(case["dates"]), case["metrics"])


def check_subset(expected: Any, actual: Any, path: str = "") -> list[dict[str, Any]]:
    """Compare every independently specified field; preserve null and wrong-type distinctions."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        mismatches = []
        for key, value in expected.items():
            field = f"{path}.{key}" if path else key
            if key not in actual:
                mismatches.append({"field": field, "expected": value, "problem": "missing"})
            else:
                mismatches.extend(check_subset(value, actual[key], field))
        return mismatches
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        equal = (
            isinstance(actual, (int, float))
            and not isinstance(actual, bool)
            and math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-8)
        )
    else:
        equal = type(actual) is type(expected) and actual == expected
    return [] if equal else [{"field": path, "expected": expected, "actual": actual, "problem": "mismatch"}]


def grade_case(case: dict[str, Any], value: Any) -> list[dict[str, Any]]:
    expected = case["expected"]
    if case["stage"] == "diagnosis":
        expected = {**expected, "comparison": comparison(case["dates"])}
    mismatches = check_subset(expected, value)
    result = value if case["stage"] == "diagnosis" else (value.get("revenueDiagnosis") if isinstance(value, dict) else None)
    if isinstance(result, dict):
        if result.get("status") == "unavailable":
            mismatches.extend(check_subset(
                {"drivers": {"orders": None, "avgTicket": None, "primary": None}}, result, "diagnosis"
            ))
        elif result.get("status") == "ready":
            try:
                drivers = result["drivers"]
                impacts_sum = Decimal(str(drivers["orders"])) + Decimal(str(drivers["avgTicket"]))
                if impacts_sum != Decimal(str(result["change"]["revenue"])):
                    mismatches.append({"field": "diagnosis.drivers", "problem": "does_not_reconcile_to_revenue_change"})
            except (KeyError, ArithmeticError, TypeError):
                mismatches.append({"field": "diagnosis.drivers", "problem": "missing_or_invalid_contributions"})
    return mismatches


def evaluate(stage: str = "all", predictions: dict[str, Any] | None = None) -> dict[str, Any]:
    cases = [case for case in load_cases() if stage in ("all", case["stage"])]
    if not cases:
        raise ValueError(f"No fixtures match stage {stage!r}")
    if predictions is not None and stage != "diagnosis":
        raise ValueError("Structured external predictions are only supported for the diagnosis stage")
    results = []
    for case in cases:
        case_id = case["id"]
        try:
            if predictions is not None:
                if case_id not in predictions:
                    results.append({"id": case_id, "stage": case["stage"], "passed": False,
                                    "differences": [{"field": "", "problem": "missing_prediction"}]})
                    continue
                actual = predictions[case_id]
            else:
                actual = run_case(case)
            differences = grade_case(case, actual)
        except Exception as exc:
            differences = [{"field": "", "problem": "execution_error", "error": f"{type(exc).__name__}: {exc}"}]
        results.append({"id": case_id, "stage": case["stage"], "passed": not differences,
                        "differences": differences})
    passed = sum(result["passed"] for result in results)
    return {
        "schemaVersion": 1,
        "kind": "offline_fixture_conformance",
        "stage": stage,
        "mode": "external_structured_predictions" if predictions is not None else "deterministic_implementation",
        "modelCalls": 0,
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "results": results,
    }


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not valid JSON")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", "dashboard", "diagnosis"), default="all")
    parser.add_argument("--predictions", type=Path, help="Optional externally supplied JSON; diagnosis stage only.")
    args = parser.parse_args()
    if args.predictions and args.stage != "diagnosis":
        parser.error("--predictions requires --stage diagnosis")
    preds = None
    if args.predictions:
        try:
            document = json.loads(args.predictions.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
            preds = document["cases"]
            if not isinstance(preds, dict):
                raise TypeError("cases must map fixture IDs to structured responses")
            unknown_ids = set(preds) - {case["id"] for case in load_cases() if case["stage"] == "diagnosis"}
            if unknown_ids:
                raise ValueError(f"Unknown diagnosis fixture IDs: {', '.join(sorted(unknown_ids))}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error(str(exc))
    report = evaluate(args.stage, preds)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return int(bool(report["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
