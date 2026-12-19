"""quality_checks: SQL data quality checks with templates, schedules, write triggers and history."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker


class QualityChecksService:
    """registry service 'quality_checks' (frozen in the api_core Registry index)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def create(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Create a check (and its schedule when spec carries `cron`). Returns the check row."""
        from . import service

        spec = dict(spec)
        cron = spec.pop("cron", None)
        tz = spec.pop("timezone", None)
        row = await service.create(self.ctx, spec)
        if cron:
            sched = self.ctx.registry.service("schedules")
            if sched is not None:
                try:
                    await sched.upsert_for_target("check", row["id"], cron, target_name=row["name"],
                                                  timezone=tz, owner=row.get("owner"), enabled=row["enabled"])
                except Exception:
                    await service.delete(self.ctx, row["id"])
                    raise
        return row

    async def run(self, check_id: int, trigger: str = "manual") -> dict[str, Any]:
        from . import engine, service

        check = await service.get(self.ctx, int(check_id))
        if check is None:
            raise service.NotFound(str(check_id))
        return await engine.run_check(self.ctx, check, trigger=trigger)


async def on_startup(ctx: Any) -> None:
    from .bundle import QualityChecksBundleProvider
    from .engine import schedule_target

    ctx.registry.register("service", "quality_checks", QualityChecksService(ctx))
    ctx.registry.register("schedule_target", "check", schedule_target)
    ctx.registry.register("bundle_provider", "quality_checks", QualityChecksBundleProvider())


FEATURE = Feature(
    id="quality_checks",
    title="Quality checks",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    on_startup=on_startup,
    optional=["schedules", "incidents"],
)
