"""import_dbt: import a dbt project from its compiled manifest.json into managed MVs, jobs and a DAG."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router

FEATURE = Feature(
    id="import_dbt",
    title="Import dbt",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["jobs", "dags", "managed_mv"],
)
