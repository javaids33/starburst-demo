"""Watermark consumer 'cost_model' (internal queries excluded), every 30s."""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core import watermark

from .store import load_pricing, upsert_events

CONSUMER = "cost_model"
INTERVAL_S = 30.0


async def process_once(ctx: Any, limit: int = 500) -> int:
    """Process one batch; returns the number of events consumed."""
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        if rows:
            await upsert_events(ctx.db, rows, await load_pricing(ctx.db))
    return len(rows)


async def run(ctx: Any) -> None:
    while True:
        try:
            while await process_once(ctx) >= 500:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("cost_model worker pass failed")
        await asyncio.sleep(INTERVAL_S)
