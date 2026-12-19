"""Hourly worker for cost_alerts."""

from __future__ import annotations

import asyncio
from typing import Any

from .evaluate import evaluate

INTERVAL_S = 3600.0


async def run(ctx: Any) -> None:
    while True:
        try:
            await evaluate(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("cost_alerts worker pass failed")
        await asyncio.sleep(INTERVAL_S)
