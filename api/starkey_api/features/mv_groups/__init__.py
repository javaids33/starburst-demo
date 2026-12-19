"""mv_groups: coordinated MV refresh. Auto-derived MV chains run as generated DAGs with hold-until-fresh."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run as run_worker


async def on_startup(ctx: Any) -> None:
    from .service import MvGroupsService

    ctx.registry.register("service", "mv_groups", MvGroupsService(ctx))


FEATURE = Feature(
    id="mv_groups",
    title="MV groups",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run_worker],
    on_startup=on_startup,
    requires=["managed_mv", "dags"],
    optional=["schedules"],
)
