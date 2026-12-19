"""freshness_sla: daily-by / max-age freshness SLAs with breach incidents (service 'freshness_sla')."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .bundle import FreshnessSlaBundleProvider
from .router import router
from .service import FreshnessSlaService
from .worker import run


async def on_startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "freshness_sla", FreshnessSlaService(ctx))
    ctx.registry.register("bundle_provider", "freshness_sla", FreshnessSlaBundleProvider())


FEATURE = Feature(
    id="freshness_sla",
    title="Freshness SLAs",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=on_startup,
    requires=["freshness", "incidents"],
)
