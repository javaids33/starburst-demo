"""Daily bucket sampler (STARKEY_BUCKET_SAMPLE_HOURS, default 24) plus retention."""

from __future__ import annotations

import asyncio
from typing import Any

from .service import prune, sample_all, sample_interval_s

FIRST_RUN_DELAY_S = 90.0  # after storage_growth's first pass so locations are known


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_RUN_DELAY_S)
    while True:
        try:
            result = await sample_all(ctx)
            if result.get("error"):
                ctx.log.warning("bucket usage sample: %s", result["error"])
            else:
                ctx.log.info("bucket usage sample: %s buckets, %s rows", len(result["buckets"]), result["stored"])
            await prune(ctx.db)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("storage_bucket_usage sample run failed")
        await asyncio.sleep(sample_interval_s())
