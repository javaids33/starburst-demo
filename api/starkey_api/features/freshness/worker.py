"""Workers: event consumer (every 2s) and snapshot scanner (on startup, then every 5 min)."""

from __future__ import annotations

import asyncio
import logging

from .feeders import process_events, scan_once
from .service import FreshnessService

log = logging.getLogger("starkey.freshness")

EVENT_INTERVAL_S = 2.0
EVENT_BATCH = 500
SCAN_INTERVAL_S = 300.0


async def _events_loop(ctx, svc: FreshnessService) -> None:  # noqa: ANN001
    while True:
        try:
            while (await process_events(ctx, svc, EVENT_BATCH))[0] >= EVENT_BATCH:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("freshness event consumer failed")
        await asyncio.sleep(EVENT_INTERVAL_S)


async def _scan_loop(ctx, svc: FreshnessService) -> None:  # noqa: ANN001
    while True:
        try:
            await scan_once(ctx, svc)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("freshness scan failed")
        await asyncio.sleep(SCAN_INTERVAL_S)


async def run(ctx) -> None:  # noqa: ANN001
    svc = ctx.registry.service("freshness") or FreshnessService(ctx)
    await asyncio.gather(_events_loop(ctx, svc), _scan_loop(ctx, svc))
