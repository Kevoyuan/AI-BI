from modules import pospal_live_data as live_data


def test_demo_uses_only_public_july_data_and_known_costs(monkeypatch, tmp_path):
    from modules import demo_dashboard
    repo = live_data.PROJECT_ROOT
    original = repo / "prewarmed_cache" / "pospal-months" / "2026-07"
    monkeypatch.setattr(live_data, "REPORT_CACHE_DIR", tmp_path)
    poison = tmp_path / "2026-07"
    poison.mkdir()
    (poison / "meta.json").write_text((original / "meta.json").read_text())

    def forbid(*args, **kwargs):
        raise AssertionError("demo accessed live upstream or private cost configuration")

    monkeypatch.setattr(live_data, "_download_month", forbid)
    monkeypatch.setattr("modules.dashboard_api.fetch_store_daily_weather", forbid)
    monkeypatch.setattr("modules.dashboard_api._load_financial_parameters", forbid)
    monkeypatch.setenv("POSPAL_USER", "mock-signed-in-store")
    monkeypatch.setenv("POSPAL_PASSWORD", "mock-signed-in-store")
    payload = demo_dashboard.get_sample_dashboard()
    assert payload["meta"]["sourceKind"] == "bundled_sample"
    assert payload["meta"]["range"] == "2026-07"
    assert payload["kpis"]["orders"] == 7109
    assert payload["metricQuality"]["loss"]["status"] == "unverified"
