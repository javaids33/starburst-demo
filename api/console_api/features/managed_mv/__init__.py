"""managed_mv: Trino Console-managed materialized views on Iceberg REST (versioned CTAS + view swap + freshness)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router


async def on_startup(ctx: Any) -> None:
    from .bundle import ManagedMvBundleProvider
    from .service import ManagedMvService, refresh_action, schedule_target

    ctx.registry.register("service", "managed_mv", ManagedMvService(ctx))
    ctx.registry.register("job_action", "managed_mv.refresh", refresh_action)
    ctx.registry.register("schedule_target", "mv", schedule_target)
    ctx.registry.register("bundle_provider", "managed_mv", ManagedMvBundleProvider())


FEATURE = Feature(
    id="managed_mv",
    title="Materialized Views",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=on_startup,
    # schedules is resolved lazily: it lists managed_mv as optional, so requiring it would be a loader cycle
    requires=["jobs", "freshness", "lineage"],
    optional=["incidents"],
)
