"""Watermark consumer 'workload_classifier': classifies each completed query_events row once.

Idempotent: the classification row is upserted by query_id, so a replay rewrites the same answer.
"""

from __future__ import annotations

import asyncio
from typing import Any

from starkey_api.core import watermark

from .store import load_rules, write_classes

CONSUMER = "workload_classifier"
BATCH = 500
INTERVAL_S = 10.0


async def classify_once(ctx: Any) -> int:
    """Classify one watermark batch. Returns the number of rows read."""
    rules = await load_rules(ctx.db)
    async with watermark.batch(ctx, CONSUMER, limit=BATCH) as rows:
        if rows:
            await write_classes(ctx.db, rows, rules)
        return len(rows)


async def run(ctx: Any) -> None:
    while True:
        try:
            n = await classify_once(ctx)
        except Exception:
            ctx.log.exception("workload_classifier batch failed; retrying")
            n = 0
        if n < BATCH:
            await asyncio.sleep(INTERVAL_S)
