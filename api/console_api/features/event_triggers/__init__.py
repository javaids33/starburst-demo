"""event_triggers: data-driven triggers on upstream Iceberg table change."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="event_triggers",
    title="Event triggers",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    optional=["jobs", "dags", "managed_mv"],
)
