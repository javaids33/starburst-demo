"""platform_metrics: one operations dashboard for the platform engineer (query, capacity, governance, cross-plane)."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import startup
from .worker import run

FEATURE = Feature(
    id="platform_metrics",
    title="Platform metrics",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["cluster_overview", "dataset_heat", "lineage", "teams", "workflow_rbac", "resource_groups", "cost_model",
              "query_editor", "jobs", "dags", "gov_inventory", "iceberg_maintenance"],
)
