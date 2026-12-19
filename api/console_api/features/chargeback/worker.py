"""Watermark consumer 'chargeback' (internal queries excluded): resolves each completed query's team."""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core import watermark

from .store import resolve_events

CONSUMER = "chargeback"
INTERVAL_S = 30.0
BATCH = 500


async def process_once(ctx: Any, limit: int = BATCH) -> int:
    async with watermark.batch(ctx, CONSUMER, limit=limit) as rows:
        if rows:
            await resolve_events(ctx, rows)
    return len(rows)


async def run(ctx: Any) -> None:
    while True:
        try:
            while await process_once(ctx) >= BATCH:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("chargeback worker pass failed")
        await asyncio.sleep(INTERVAL_S)
