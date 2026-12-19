"""tuning_advisor: config tuning findings (queueing, spill, limits, planning) from query_events aggregates."""

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="tuning_advisor",
    title="Tuning advisor",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["catalogs_admin", "resource_groups", "iceberg_maintenance"],
)
