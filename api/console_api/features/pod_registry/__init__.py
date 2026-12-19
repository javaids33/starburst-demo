"""pod_registry: embedded data pods register and heartbeat here; service 'pod_registry' exposes list_tables()."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import PodRegistryService


async def startup(ctx) -> None:
    ctx.registry.register("service", "pod_registry", PodRegistryService(ctx))


FEATURE = Feature(
    id="pod_registry",
    title="Data pods",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
)
