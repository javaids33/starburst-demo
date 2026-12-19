from pathlib import Path
from typing import Any

from console_api.core.feature import Feature

from .router import router
from .service import IncidentsService
from .worker import run


async def startup(ctx: Any) -> None:
    from . import rules

    svc = IncidentsService(ctx)
    ctx.registry.register("service", "incidents", svc)

    @ctx.bus.on("run.finished")
    async def _on_run_finished(evt: dict[str, Any]) -> None:
        await rules.handle_run_finished(svc, evt)


FEATURE = Feature(
    id="incidents",
    title="Incidents",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["cluster_overview", "lineage", "workload_classifier"],
)
