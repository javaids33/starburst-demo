"""repl_jobs: managed replication jobs into Iceberg (full reload and watermark MERGE)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router


class ReplJobsService:
    """registry service 'repl_jobs' (schedules resolves targets by name through resolve_target)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def get(self, job_id: Any) -> dict[str, Any] | None:
        from . import service

        return await service.get(self.ctx, job_id)

    async def run(self, job_id: Any, trigger: str = "manual", run_as: str | None = None) -> str:
        from . import engine

        return await engine.start_run(self.ctx, int(job_id), trigger, run_as)

    async def pause(self, job_id: Any, reason: str) -> dict[str, Any]:
        from . import service

        return await service.set_paused(self.ctx, job_id, reason)

    async def resolve_target(self, target_type: str, name: str) -> str | None:
        from . import service

        row = await service.get_by_name(self.ctx, name)
        return str(row["id"]) if row else None


async def on_startup(ctx: Any) -> None:
    from .engine import schedule_target

    ctx.registry.register("service", "repl_jobs", ReplJobsService(ctx))
    ctx.registry.register("schedule_target", "repl", schedule_target)


FEATURE = Feature(
    id="repl_jobs",
    title="Replication jobs",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=on_startup,
)
