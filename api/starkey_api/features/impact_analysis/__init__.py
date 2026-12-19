"""impact_analysis: downstream impact of a table plus a registry of dashboards/apps that consume data."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .service import startup

FEATURE = Feature(
    id="impact_analysis",
    title="Impact analysis",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
    requires=["lineage"],
    optional=["usage", "gov_tags"],
)
