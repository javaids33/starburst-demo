"""Sampler loop: every 30 seconds compare each pod table's served snapshot with the Iceberg head."""

from __future__ import annotations

import asyncio
from typing import Any

from .service import SAMPLE_INTERVAL_S, prune, sample_all

FIRST_RUN_DELAY_S = 10.0


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_RUN_DELAY_S)
    while True:
        try:
            result = await sample_all(ctx)
            if result.get("error"):
                ctx.log.warning("pod_freshness sample: %s", result["error"])
            await prune(ctx.db)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("pod_freshness sample run failed")
        await asyncio.sleep(SAMPLE_INTERVAL_S)
