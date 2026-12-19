"""business_logic: portable business logic registry (managed views, routines, snippets) as bundle assets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.feature import Feature
from .router import router
from .worker import run


async def on_startup(ctx: Any) -> None:
    from .bundle import BusinessLogicBundleProvider
    from .service import BusinessLogicService

    ctx.registry.register("service", "business_logic", BusinessLogicService(ctx))
    ctx.registry.register("bundle_provider", "business_logic", BusinessLogicBundleProvider())


FEATURE = Feature(
    id="business_logic",
    title="Business logic",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=on_startup,
    requires=["sql_lint"],
)
