"""Workers: event ingest (watermark + bus fast path) and the 10-minute view scan."""

from __future__ import annotations

import asyncio
from typing import Any

from . import ingest, views

POLL_S = 5.0
VIEW_INTERVAL_S = 600.0


async def ingest_worker(ctx: Any) -> None:
    """Drain on start, then on every query.completed bus event or every POLL_S (the bus is at-most-once, the
    watermark guarantees completeness)."""
    sub = ctx.bus.subscribe("query.completed")
    try:
        while True:
            try:
                await ingest.drain(ctx)
            except asyncio.CancelledError:
                raise
            except Exception:
                ctx.log.exception("lineage ingest failed")
            try:
                await sub.get(timeout=POLL_S)
                while not sub.queue.empty():  # coalesce a burst into one drain
                    sub.queue.get_nowait()
                await asyncio.sleep(0.2)
            except TimeoutError:
                pass
    finally:
        sub.close()


async def views_worker(ctx: Any) -> None:
    while True:
        try:
            await views.rescan(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("lineage view scan failed")
        await asyncio.sleep(VIEW_INTERVAL_S)
