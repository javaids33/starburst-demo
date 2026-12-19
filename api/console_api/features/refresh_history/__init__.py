from typing import Any

from console_api.core.feature import Feature

from .router import router


async def startup(ctx: Any) -> None:
    # Read-only feature: nothing to register.
    return None


FEATURE = Feature(
    id="refresh_history",
    title="Refresh history",
    router=router,
    on_startup=startup,
    optional=["jobs", "dags", "managed_mv_api", "schedules"],
)
