"""iceberg_maintenance: Iceberg optimize / expire_snapshots / remove_orphan_files policies as scheduled jobs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker


async def on_startup(ctx: Any) -> None:  # nothing to register; the feature only consumes jobs and schedules
    return None


FEATURE = Feature(
    id="iceberg_maintenance",
    title="Iceberg maintenance",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    on_startup=on_startup,
    requires=["jobs", "schedules"],
)
