"""schedules: generic cron scheduler for jobs, DAGs, MVs, checks and replication."""

from pathlib import Path

from console_api.core.feature import Feature

from .registry_hooks import startup
from .router import router
from .worker import run

FEATURE = Feature(
    id="schedules",
    title="Schedules",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["incidents", "jobs", "dags", "managed_mv", "quality_checks", "repl_jobs"],
)
