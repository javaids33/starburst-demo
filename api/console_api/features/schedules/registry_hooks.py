"""on_startup: register the `schedules` service and bundle provider."""

from __future__ import annotations

from typing import Any

from . import service
from .bundle import SchedulesBundleProvider


class SchedulesService:
    """registry service 'schedules' (frozen in api_core Registry index)."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    async def upsert_for_target(self, target_type: str, target_id: Any, cron: str, **opts: Any) -> dict[str, Any]:
        return await service.upsert_for_target(self._ctx, target_type, target_id, cron, **opts)

    async def list_for_target(self, target_type: str, target_id: Any) -> list[dict[str, Any]]:
        return await service.list_for_target(self._ctx, target_type, target_id)

    async def pause_for_target(self, target_type: str, target_id: Any, name: str | None = None) -> int:
        return await service.pause_for_target(self._ctx, target_type, target_id, name)

    async def delete_for_target(self, target_type: str, target_id: Any) -> int:
        return await service.delete_for_target(self._ctx, target_type, target_id)


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", "schedules", SchedulesService(ctx))
    ctx.registry.register("bundle_provider", "schedules", SchedulesBundleProvider())
