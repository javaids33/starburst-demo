"""environments: environment registry (dev/uat/prod), remote ping and the env switcher's current env.

Service 'environments' is registered in on_startup (registry only). Other features resolve it lazily:
    svc = ctx.registry.service("environments")  # may be None
    url = await svc.trino_url(name)              # None when unknown
The local environment (name = CONSOLE_ENV, is_local) is seeded from settings on startup.
"""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import EnvironmentsService, seed_local


async def startup(ctx) -> None:
    ctx.registry.register("service", "environments", EnvironmentsService(ctx))
    await seed_local(ctx)


FEATURE = Feature(
    id="environments",
    title="Environments",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
)
