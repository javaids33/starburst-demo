"""pod_freshness: how far each embedded data pod's served snapshot lags the Iceberg head; service 'pod_freshness'."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import PodFreshnessService
from .worker import run


async def startup(ctx) -> None:
    ctx.registry.register("service", "pod_freshness", PodFreshnessService(ctx))


FEATURE = Feature(
    id="pod_freshness",
    title="Pod freshness",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    requires=["pod_registry"],
)
