"""gov_comment_sync: mirror governance tags into Trino COMMENT tails and import existing tails."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_comment_sync",
    title="Governance comment sync",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["gov_tags"],
    optional=["gov_inventory"],
)
