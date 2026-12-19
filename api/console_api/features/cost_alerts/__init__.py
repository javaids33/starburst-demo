"""cost_alerts: cost spike, daily/monthly budget and runaway-query alerts.

Opens cost incidents through the 'incidents' service."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .worker import run

FEATURE = Feature(
    id="cost_alerts",
    title="Cost alerts",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    requires=["cost_model", "chargeback"],
    optional=["incidents"],
)
