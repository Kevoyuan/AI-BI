from modules import dashboard_cache as cache
from modules.dashboard_api import DashboardQuery


def _entry(monkeypatch, query):
    monkeypatch.setattr(cache, "_entries", {})
    key = cache._key(query)
    cache._entries[key] = cache._Entry(query, building=True)
    return key


def test_sample_does_not_attempt_a_live_refresh_without_credentials(monkeypatch):
    query = DashboardQuery(2026, 7)
    key = _entry(monkeypatch, query)
    monkeypatch.delenv("POSPAL_USER", raising=False)
    monkeypatch.delenv("POSPAL_PASSWORD", raising=False)
    calls = []

    def build(_query, **kwargs):
        calls.append(kwargs)
        return {"source": "fixture", "meta": {"sourceKind": "bundled_sample", "dataStale": True}}

    monkeypatch.setattr(cache, "get_dashboard_payload", build)
    cache._build(key, query, False)
    assert len(calls) == 1
    assert cache.get(query, refresh=True)[0] == cache.STALE
    assert not cache._entries[key].building


def test_fallback_returned_after_live_refresh_is_still_stale(monkeypatch):
    query = DashboardQuery(2026, 7)
    key = _entry(monkeypatch, query)
    monkeypatch.setenv("POSPAL_USER", "fixture")
    monkeypatch.setenv("POSPAL_PASSWORD", "fixture")
    calls = []

    def build(_query, **kwargs):
        calls.append(kwargs)
        return {"meta": {"sourceKind": "pospal", "dataStale": True}}

    monkeypatch.setattr(cache, "get_dashboard_payload", build)
    cache._build(key, query, False)
    assert len(calls) == 2
    assert cache._entries[key].stale
    assert not cache._entries[key].building
