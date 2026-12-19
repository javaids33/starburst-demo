"""Worker: fill metadata gaps for a bounded number of tables every 15 minutes."""

from __future__ import annotations

import asyncio
import logging

from .service import AiFillService

log = logging.getLogger("console.gov_ai_fill")

INTERVAL_S = 900.0
STARTUP_DELAY_S = 60.0


async def run(ctx) -> None:  # noqa: ANN001
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        try:
            out = await AiFillService(ctx).run_batch()
            log.info("gov_ai_fill batch: %s", out)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gov_ai_fill batch failed")
        await asyncio.sleep(INTERVAL_S)
