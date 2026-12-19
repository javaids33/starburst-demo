"""workflow_templates: parameterised job templates (self-service gallery) that instantiate jobs_api jobs."""

from __future__ import annotations

from pathlib import Path

from ...core.feature import Feature
from .router import router

FEATURE = Feature(
    id="workflow_templates",
    title="Workflow templates",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    requires=["jobs"],
)
