"""Write-trigger worker: watermark consumer 'quality_checks' on query_events."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import engine

log = logging.getLogger("console.quality_checks")
INTERVAL_S = 5.0


async def run(ctx: Any) -> None:
    while True:
        try:
            while await engine.process_writes(ctx) >= 500:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("quality_checks: write trigger pass failed")
        await asyncio.sleep(INTERVAL_S)
