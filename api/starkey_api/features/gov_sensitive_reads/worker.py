"""Watermark consumer: every 2s, drain batches of 200 completed queries."""

from __future__ import annotations

import asyncio
import logging

from .ingest import BATCH, process_batch

log = logging.getLogger("starkey.gov_sensitive_reads")
INTERVAL_S = 2.0


async def run(ctx) -> None:  # noqa: ANN001
    while True:
        try:
            while (await process_batch(ctx))[0] >= BATCH:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gov_sensitive_reads consumer failed")
        await asyncio.sleep(INTERVAL_S)
