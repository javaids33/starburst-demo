"""Sampler: one row in cluster_overview_samples every SAMPLE_INTERVAL_S seconds; prunes past retention."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from .service import RETENTION_DAYS, SAMPLE_INTERVAL_S, collect_sample, prune, store_sample

PRUNE_EVERY_TICKS = 240  # roughly hourly at 15s


async def sample_once(ctx: Any, now: datetime | None = None) -> dict[str, Any]:
    sample = await collect_sample(ctx.trino, now)
    await store_sample(ctx.db, sample)
    return sample


async def run(ctx: Any) -> None:
    ticks = 0
    while True:
        try:
            await sample_once(ctx)
            if ticks % PRUNE_EVERY_TICKS == 0:
                removed = await prune(ctx.db, RETENTION_DAYS)
                if removed:
                    ctx.log.info("pruned %s cluster samples older than %s days", removed, RETENTION_DAYS)
            ticks += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("cluster_overview sample failed")
        await asyncio.sleep(SAMPLE_INTERVAL_S)
