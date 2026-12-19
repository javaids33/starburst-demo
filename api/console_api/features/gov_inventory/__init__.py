"""gov_inventory: catalog object inventory (catalog, schema, table, view, column) synced for governance."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="gov_inventory",
    title="Governance object inventory",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["gov_tags"],
)
