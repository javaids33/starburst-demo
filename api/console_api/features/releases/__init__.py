"""releases: planned releases of catalog changes (schema, table, column, view and MV changes) instead of scripts.

A release is a named change set with a target environment and an apply window, built from a catalog JSON diff,
an uploaded catalog JSON or hand-written DDL. Planning validates with sql_lint (EXPLAIN only) and scores the
impact per object. Applying records rollback info first and runs the statements one by one through core.trino.
Scheduled releases register the schedule_target 'release' with the schedules feature, so they show on the Calendar.
"""

from pathlib import Path
from typing import Any

from console_api.core.feature import Feature

from .router import router
from .service import ReleaseService, schedule_target
from .worker import run


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", "releases", ReleaseService(ctx))
    ctx.registry.register("schedule_target", "release", schedule_target)


FEATURE = Feature(
    id="releases",
    title="Releases",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["schedules", "sql_lint", "impact_analysis", "lineage", "gov_tags", "notify", "catalog_as_code"],
)
