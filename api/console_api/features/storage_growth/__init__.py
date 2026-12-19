"""Storage growth: hourly per-table Iceberg size samples from $files/$snapshots/$properties, with trend reads."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="storage_growth",
    title="Storage growth",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
)
