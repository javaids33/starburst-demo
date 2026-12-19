"""nl2sql_context: schema context builder for NL-to-SQL prompts."""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .service import Nl2SqlContextService
from .worker import run


async def startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "nl2sql_context", Nl2SqlContextService(ctx))


FEATURE = Feature(
    id="nl2sql_context",
    title="NL2SQL context",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["usage", "gov_tags"],
)
