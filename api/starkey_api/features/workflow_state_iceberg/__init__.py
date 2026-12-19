"""workflow_state_iceberg: workflow definitions and run history mirrored into Iceberg (portable, time-travel)."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker

FEATURE = Feature(
    id="workflow_state_iceberg",
    title="Workflow state in Iceberg",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    requires=["jobs"],
    optional=["dags", "managed_mv"],
)
