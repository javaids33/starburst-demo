"""Reconcile every 10 minutes and on tag.changed (coalesced)."""

from __future__ import annotations

import asyncio
from typing import Any

from .propagate import reconcile

INTERVAL_S = 600.0


async def run(ctx: Any) -> None:
    sub = ctx.bus.subscribe("tag.changed")
    try:
        while True:
            try:
                await reconcile(ctx)
            except asyncio.CancelledError:
                raise
            except Exception:
                ctx.log.exception("gov_tag_propagation reconcile failed")
            try:
                await sub.get(timeout=INTERVAL_S)
                await asyncio.sleep(0.5)  # coalesce a burst (our own writes echo as tag.changed)
                while not sub.queue.empty():
                    sub.queue.get_nowait()
            except TimeoutError:
                pass
    finally:
        sub.close()

