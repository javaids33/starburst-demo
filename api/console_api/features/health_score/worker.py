"""Recompute health scores every 5 minutes."""

from __future__ import annotations

import asyncio
import logging

from .service import HealthScoreService

log = logging.getLogger("console.health_score")
INTERVAL_S = 300.0


async def run(ctx) -> None:  # noqa: ANN001
    svc = ctx.registry.service("health_score") or HealthScoreService(ctx)
    while True:
        try:
            await svc.compute_all()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("health_score computation failed")
        await asyncio.sleep(INTERVAL_S)
