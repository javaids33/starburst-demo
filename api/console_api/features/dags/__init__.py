"""dags: SQL DAGs with validation, dependency-ordered execution and hold-and-explain."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker


async def on_startup(ctx: Any) -> None:
    from .bundle import DagsBundleProvider
    from .registry_api import DagsService, schedule_target

    ctx.registry.register("service", "dags", DagsService(ctx))
    ctx.registry.register("schedule_target", "dag", lambda c, target_id, params, trigger: schedule_target(
        c, target_id, params, trigger))
    ctx.registry.register("bundle_provider", "dags", DagsBundleProvider())


FEATURE = Feature(
    id="dags",
    title="DAGs",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    on_startup=on_startup,
    requires=["jobs"],
    optional=["schedules", "workflow_rbac"],
)
