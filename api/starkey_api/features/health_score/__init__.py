"""health_score: health score per table and data product (service 'health_score')."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .service import HealthScoreService
from .worker import run


async def on_startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "health_score", HealthScoreService(ctx))


FEATURE = Feature(
    id="health_score",
    title="Health score",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=on_startup,
    requires=["freshness_sla", "quality_checks", "usage", "incidents"],
)
