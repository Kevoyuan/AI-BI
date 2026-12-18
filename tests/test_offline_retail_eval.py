from evals.retail import evaluate, grade_case, load_cases


def test_retail_conformance_fixtures():
    report = evaluate()
    assert report["modelCalls"] == 0
    assert 12 <= report["total"] <= 15
    assert report["failed"] == 0, [result for result in report["results"] if not result["passed"]]


def test_prediction_comparator_rejects_wrong_day_and_fabricated_drivers():
    case = next(case for case in load_cases() if case["id"] == "zero_order_denominator_refuses_drivers")
    failures = grade_case(case, {
        "status": "unavailable", "reason": "no_orders",
        "comparison": {"baseline": {"dateFrom": "2026-07-02", "dateTo": "2026-07-07"},
                       "current": {"dateFrom": "2026-07-08", "dateTo": "2026-07-14"}},
        "drivers": {"orders": 50, "avgTicket": None, "primary": None},
    })
    assert {failure["field"] for failure in failures} == {"comparison.baseline.dateFrom", "diagnosis.drivers.orders"}
