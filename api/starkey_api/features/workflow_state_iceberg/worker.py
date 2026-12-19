"""Sync loop: every 30s mirror new definitions and finished runs into Iceberg."""

from __future__ import annotations

import asyncio
from typing import Any

from . import sync

INTERVAL_S = 30.0
FIRST_DELAY_S = 5.0


async def run(ctx: Any) -> None:
    await asyncio.sleep(FIRST_DELAY_S)
    while True:
        try:
            res = await sync.sync_once(ctx)
            if res.get("definitions") or res.get("runs"):
                ctx.log.info("workflow_state_iceberg sync: %s", res)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("workflow_state_iceberg sync failed")
        await asyncio.sleep(INTERVAL_S)
