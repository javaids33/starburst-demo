"""teams: team registry, memberships and user/tag/source-to-team mappings.

Service 'teams' and bundle provider 'teams' are registered in on_startup (registry only, no cross-feature calls).
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .bundle import TeamsBundleProvider
from .router import router
from .service import TeamsService


async def startup(ctx) -> None:
    ctx.registry.register("service", "teams", TeamsService(ctx))
    ctx.registry.register("bundle_provider", "teams", TeamsBundleProvider())


FEATURE = Feature(
    id="teams",
    title="Teams",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
    optional=["gov_tags"],
)
