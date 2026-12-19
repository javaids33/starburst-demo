"""anomalies: Runtime anomaly detection with likely cause (growth, plan change, queueing, connector latency)."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="anomalies",
    title="Runtime anomalies",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["incidents", "workload_classifier"],
)
