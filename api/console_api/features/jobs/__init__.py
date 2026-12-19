"""jobs: SQL job registry (versioned) and run engine."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker


async def on_startup(ctx: Any) -> None:
    from .bundle import JobsBundleProvider
    from .registry_api import JobsService, schedule_target

    ctx.registry.register("service", "jobs", JobsService(ctx))
    ctx.registry.register("schedule_target", "job", lambda c, target_id, params, trigger: schedule_target(
        c, target_id, params, trigger))
    ctx.registry.register("bundle_provider", "jobs", JobsBundleProvider())


FEATURE = Feature(
    id="jobs",
    title="Jobs",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    on_startup=on_startup,
    optional=["workflow_rbac", "sql_lint"],
)
