"""A public, network-free dashboard built only from the shipped July fixture."""
from functools import lru_cache

from modules.dashboard_api import DashboardQuery, build_dashboard_payload
from modules.pospal_live_data import load_bundled_sample


@lru_cache(maxsize=1)
def _july_sample():
    return build_dashboard_payload(
        load_bundled_sample(2026, 7),
        DashboardQuery(2026, 7),
        financial_params={"固定支出": 5000.0, "原料成本比": 0.4, "运营管理": 0.0438},
    )


def get_sample_dashboard():
    # Allow route-specific keys such as snapshotId without overwriting the cache.
    return dict(_july_sample())
