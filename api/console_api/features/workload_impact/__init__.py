"""workload_impact: dashboard and prod-app failures become incidents; per-app status board."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="workload_impact",
    title="Workload health",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["incidents", "workload_classifier"],
    optional=["anomalies"],
)
