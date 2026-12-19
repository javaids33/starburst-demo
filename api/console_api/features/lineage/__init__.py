"""lineage: table/column lineage graph built from query events and view definitions."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import startup
from .worker import ingest_worker, views_worker

FEATURE = Feature(
    id="lineage",
    title="Lineage",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[ingest_worker, views_worker],
    on_startup=startup,
)
