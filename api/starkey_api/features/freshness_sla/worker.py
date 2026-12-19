"""Evaluate every enabled SLA every 60s."""

from __future__ import annotations

import asyncio
import logging

from .service import FreshnessSlaService

log = logging.getLogger("starkey.freshness_sla")
INTERVAL_S = 60.0


async def run(ctx) -> None:  # noqa: ANN001
    svc = ctx.registry.service("freshness_sla") or FreshnessSlaService(ctx)
    while True:
        try:
            await svc.evaluate_all()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("freshness_sla evaluation failed")
        await asyncio.sleep(INTERVAL_S)
