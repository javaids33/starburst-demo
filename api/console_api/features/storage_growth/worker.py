"""Sampler loop: one run every CONSOLE_STORAGE_SAMPLE_MINUTES (default 60), then retention reduction."""

from __future__ import annotations

import asyncio
from typing import Any

from .service import prune, sample_all, sample_interval_s

FIRST_RUN_DELAY_S = 30.0


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_RUN_DELAY_S)  # let Trino and Postgres settle after startup
    while True:
        try:
            result = await sample_all(ctx)
            if result.get("error"):
                ctx.log.warning("storage sample run: %s", result["error"])
            else:
                ctx.log.info(
                    "storage sample: %s/%s tables stored, %s failed",
                    result.get("stored"),
                    result.get("sampled"),
                    len(result.get("failed") or []),
                )
            reduced = await prune(ctx.db)
            if reduced:
                ctx.log.info("storage retention: reduced %s old samples to daily", reduced)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("storage_growth sample run failed")
        await asyncio.sleep(sample_interval_s())
