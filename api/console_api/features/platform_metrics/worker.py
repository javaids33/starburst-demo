# ruff: noqa: E501
"""Worker: query_events -> hourly rollups (watermark consumers `platform_metrics`, `platform_metrics_internal`),
cluster samples -> capacity hours, resource-group samples, cost hours, audit snapshots, API 4xx flush."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from console_api.core import watermark

from . import apilog, audit, capacity, recompute, rollup

CONSUMER = "platform_metrics"
CONSUMER_INTERNAL = "platform_metrics_internal"
BATCH = 2000
POLL_S = 30.0
FIRST_DELAY_S = 12.0
PRUNE_DAYS = 400
COST_EVERY_S = 600.0
PRUNE_TABLES = (("platform_metrics_hourly", "hour"), ("platform_metrics_errors", "hour"), ("platform_metrics_hist", "hour"),
                ("platform_metrics_groups", "hour"), ("platform_metrics_tables", "hour"), ("platform_metrics_internal", "hour"),
                ("platform_metrics_capacity", "hour"), ("platform_metrics_rg", "hour"), ("platform_metrics_cost", "hour"),
                ("platform_metrics_fingerprints", "day"), ("platform_metrics_denials", "ts"), ("platform_metrics_memory", "ts"),
                ("platform_metrics_api", "hour"), ("platform_metrics_audit", "ts"))
_last = {"cost": 0.0, "prune": 0.0}


async def consume(ctx: Any, max_batches: int = 50) -> int:
    total = 0
    for _ in range(max_batches):
        async with watermark.batch(ctx, CONSUMER, limit=BATCH) as rows:
            await rollup.store(ctx.db, rollup.aggregate(rows))
        total += len(rows)
        if len(rows) < BATCH:
            break
    return total


async def consume_internal(ctx: Any, max_batches: int = 50) -> int:
    total = 0
    for _ in range(max_batches):
        async with watermark.batch(ctx, CONSUMER_INTERNAL, limit=BATCH, include_internal=True) as rows:
            await rollup.store_internal(ctx.db, rollup.aggregate_internal(rows))
        total += len(rows)
        if len(rows) < BATCH:
            break
    return total


async def refresh_all(ctx: Any, full_cost: bool = False) -> dict[str, Any]:
    """One full pass (also behind POST /refresh)."""
    async with recompute.LOCK:
        return await _refresh_all(ctx, full_cost)


async def _refresh_all(ctx: Any, full_cost: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"events": await consume(ctx), "internal_events": await consume_internal(ctx)}
    out["capacity_hours"] = await capacity.fold_samples(ctx.db)
    out["audit"] = await audit.snapshot_once(ctx.db)
    out["api_denials_flushed"] = await apilog.flush(ctx.db)
    await capacity.refresh_cost(ctx.db, full=full_cost)
    return out


async def tick(ctx: Any) -> None:
    async with recompute.LOCK:
        await _tick(ctx)


async def _tick(ctx: Any) -> None:
    n = await consume(ctx)
    m = await consume_internal(ctx)
    if n or m:
        ctx.log.info("platform_metrics: rolled up %s events (%s internal)", n, m)
    await capacity.fold_samples(ctx.db)
    try:
        await capacity.sample_resource_groups(ctx)
    except Exception:
        ctx.log.warning("platform_metrics: resource-group sample failed", exc_info=True)
    await audit.snapshot_once(ctx.db)
    await apilog.flush(ctx.db)
    now = time.monotonic()
    if now - _last["cost"] >= COST_EVERY_S:
        _last["cost"] = now
        await capacity.refresh_cost(ctx.db)
    if now - _last["prune"] >= 3600:
        _last["prune"] = now
        for table, col in PRUNE_TABLES:
            await ctx.db.execute(f"DELETE FROM {table} WHERE {col} < now() - interval '{PRUNE_DAYS} days'")


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_DELAY_S)
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("platform_metrics tick failed")
        await asyncio.sleep(POLL_S)
