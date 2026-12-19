"""repl_schema_drift: detect source/target schema drift for replication jobs and evolve or pause."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router


class ReplSchemaDriftService:
    """registry service 'repl_schema_drift' (repl_jobs calls check before each run)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def check(self, job_id: Any) -> dict[str, Any]:
        from . import service

        return await service.check(self.ctx, int(job_id))


async def on_startup(ctx: Any) -> None:
    ctx.registry.register("service", "repl_schema_drift", ReplSchemaDriftService(ctx))


FEATURE = Feature(
    id="repl_schema_drift",
    title="Replication schema drift",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=on_startup,
    requires=["repl_jobs"],
)
