"""gov_ai_fill: AI (and heuristic) suggestions for missing descriptions, domains and sensitivity."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_ai_fill",
    title="Governance AI fill",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["gov_tags", "gov_inventory"],
    optional=["llm_gateway"],
)
