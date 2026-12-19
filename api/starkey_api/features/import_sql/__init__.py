"""import_sql: import SQL files/folders as jobs plus an inferred DAG."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router

FEATURE = Feature(
    id="import_sql",
    title="Import SQL",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["jobs", "dags"],
)
