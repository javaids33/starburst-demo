"""Worker: consume query_events into the daily rollup (watermark consumer `dataset_heat`), refresh the inventory."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from console_api.core import watermark

from . import config as cfgmod
from . import inventory, rollup

CONSUMER = "dataset_heat"
BATCH = 2000
POLL_S = 15.0
FIRST_DELAY_S = 10.0
PRUNE_DAYS = 400
_last_inventory = 0.0
_last_prune = 0.0


async def mv_fqns(db: Any) -> set[str]:
    try:
        rows = await db.fetch("SELECT catalog, schema_name, name FROM managed_mv_defs")
    except Exception:
        return set()
    return {f"{r['catalog']}.{r['schema_name']}.{r['name']}".lower() for r in rows}


async def consume(ctx: Any, max_batches: int = 50) -> int:
    """Drain pending events (up to max_batches * BATCH). Returns events consumed."""
    mvs = await mv_fqns(ctx.db)
    total = 0
    for _ in range(max_batches):
        async with watermark.batch(ctx, CONSUMER, limit=BATCH) as rows:
            await rollup.store(ctx.db, rollup.aggregate(rows, mvs))
        total += len(rows)
        if len(rows) < BATCH:
            break
    return total


async def refresh_inventory(ctx: Any) -> dict[str, Any]:
    cfg = await cfgmod.load(ctx.db)
    return await inventory.refresh(ctx, cfg, await mv_fqns(ctx.db))


async def tick(ctx: Any) -> None:
    global _last_inventory, _last_prune
    n = await consume(ctx)
    if n:
        ctx.log.info("dataset_heat: rolled up %s query events", n)
    now = time.monotonic()
    cfg = await cfgmod.load(ctx.db)
    if now - _last_inventory >= float(cfg["inventory_minutes"]) * 60:
        _last_inventory = now
        res = await inventory.refresh(ctx, cfg, await mv_fqns(ctx.db))
        ctx.log.info("dataset_heat inventory: %s", res)
    if now - _last_prune >= 3600:
        _last_prune = now
        await ctx.db.execute("DELETE FROM dataset_heat_daily WHERE day < current_date - %s", PRUNE_DAYS)
        await ctx.db.execute(
            "DELETE FROM dataset_heat_objects WHERE NOT present AND last_seen < now() - interval '90 days'")


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_DELAY_S)
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("dataset_heat tick failed")
        await asyncio.sleep(POLL_S)
