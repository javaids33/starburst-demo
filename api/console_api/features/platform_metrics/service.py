# ruff: noqa: E501
"""Registry service `platform_metrics`: lets other features read a compact health summary (no cross-feature writes)."""

from __future__ import annotations

from typing import Any

from . import apilog

FEATURE_ID = "platform_metrics"


class MetricsService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def summary(self, days: float = 1) -> dict[str, Any]:
        r = await self.ctx.db.fetchrow(
            "SELECT COALESCE(sum(queries), 0) AS queries, COALESCE(sum(failed), 0) AS failed, COALESCE(sum(denied), 0) AS denied "
            "FROM platform_metrics_hourly WHERE hour >= now() - make_interval(secs => %s)", days * 86400)
        q = int(r["queries"]) if r else 0
        return {"queries": q, "failed": int(r["failed"]) if r else 0, "denied": int(r["denied"]) if r else 0}


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", FEATURE_ID, MetricsService(ctx))
    apilog.attach()
