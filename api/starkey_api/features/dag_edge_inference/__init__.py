"""dag_edge_inference: suggest DAG edges from observed writes and reads of jobs."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router

FEATURE = Feature(
    id="dag_edge_inference",
    title="DAG edge suggestions",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["dags", "jobs"],
    optional=["lineage"],
)
