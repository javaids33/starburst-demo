from pathlib import Path

from console_api.core.feature import Feature

from .ingest import run
from .router import router

FEATURE = Feature(
    id="usage",
    title="Usage analytics",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["workload_classifier"],
)
