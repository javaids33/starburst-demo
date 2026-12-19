"""workload_classifier: Workload type breakdown (ad hoc / dashboard / workflow / prod app) from query_events."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="workload_classifier",
    title="Workload types",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
)
