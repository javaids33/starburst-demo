"""cost_model: allocated query cost (pricing config, per-query cost, summaries, top spenders)."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import CostService
from .worker import run


async def startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "cost_model", CostService(ctx))


FEATURE = Feature(
    id="cost_model",
    title="Cost model",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
)
