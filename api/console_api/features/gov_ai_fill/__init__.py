"""gov_ai_fill: AI (and heuristic) suggestions for missing descriptions, domains and sensitivity."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import AiFillService
from .worker import run


async def startup(ctx) -> None:
    # gov_coverage's POST /gaps/fill calls registry service 'gov_ai_fill'.generate(fqn)
    ctx.registry.register("service", "gov_ai_fill", AiFillService(ctx))

FEATURE = Feature(
    id="gov_ai_fill",
    title="Governance AI fill",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    requires=["gov_tags", "gov_inventory"],
    optional=["llm_gateway"],
)
