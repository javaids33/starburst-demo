"""Connector health: per-catalog SELECT 1 probes, per-minute error-rate rollup from query_events.

Registers service `connector_health` (error_rate, probe) on startup.
"""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import startup
from .worker import run

FEATURE = Feature(
    id="connector_health",
    title="Connector health",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
)
