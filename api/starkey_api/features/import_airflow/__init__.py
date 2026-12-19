"""import_airflow: import Airflow SQL DAGs by static AST analysis (uploaded code is never executed)."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router

FEATURE = Feature(
    id="import_airflow",
    title="Import Airflow",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["jobs", "dags"],
    optional=["schedules", "workflow_rbac"],
)
