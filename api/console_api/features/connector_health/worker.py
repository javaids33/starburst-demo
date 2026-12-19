"""Background loop: fold query_events into the per-minute rollup, probe every catalog, prune past retention."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .service import BATCH, probe_all, prune, rollup_once

POLL_S = 30.0
PRUNE_EVERY_S = 3600.0

log = logging.getLogger("console.connector_health")


async def tick(ctx: Any) -> None:
    """One cycle. Rollup and probes fail independently."""
    try:
        while await rollup_once(ctx, BATCH) >= BATCH:
            pass
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("connector_health rollup failed")
    try:
        await probe_all(ctx)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("connector_health probes failed")


async def run(ctx: Any) -> None:
    last_prune = -PRUNE_EVERY_S
    while True:
        await tick(ctx)
        if time.monotonic() - last_prune >= PRUNE_EVERY_S:
            try:
                await prune(ctx.db)
                last_prune = time.monotonic()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("connector_health prune failed")
        await asyncio.sleep(POLL_S)
