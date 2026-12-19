"""chargeback: team chargeback/showback reports with budgets, idle allocation and immutable snapshots."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="chargeback",
    title="Chargeback",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["cost_model", "teams"],
    optional=["workload_classifier"],
)
