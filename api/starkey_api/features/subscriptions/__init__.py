from pathlib import Path
from typing import Any

from starkey_api.core.feature import Feature

from . import service
from .router import router


async def startup(ctx: Any) -> None:
    @ctx.bus.on("incident.opened")
    async def _opened(evt: dict[str, Any]) -> None:
        await service.on_incident_opened(ctx, evt)

    @ctx.bus.on("incident.resolved")
    async def _resolved(evt: dict[str, Any]) -> None:
        await service.on_incident_resolved(ctx, evt)


FEATURE = Feature(
    id="subscriptions",
    title="Subscriptions",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
    requires=["incidents", "notify"],
    optional=["lineage", "teams"],
)
