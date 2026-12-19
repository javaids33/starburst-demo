"""freshness: last-refreshed tracker for every table/view/MV (service 'freshness', view console_freshness)."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import FreshnessService
from .worker import run


async def on_startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "freshness", FreshnessService(ctx))


FEATURE = Feature(
    id="freshness",
    title="Freshness",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=on_startup,
    optional=["lineage"],
)
