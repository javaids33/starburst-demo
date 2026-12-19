"""gov_tags: governance tags and contacts with inheritance, history and a suggestion queue."""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import GovTagsService


async def on_startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("service", "gov_tags", GovTagsService(ctx))


FEATURE = Feature(
    id="gov_tags",
    title="Governance tags",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=on_startup,
)
