"""Background pass: drain the writer consumer and queue owner/team suggestions."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .service import process_once

log = logging.getLogger("starkey.gov_owner_inference")

INTERVAL_S = 60.0


async def run(ctx: Any) -> None:
    while True:
        try:
            await process_once(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gov_owner_inference: pass failed")
        await asyncio.sleep(INTERVAL_S)
