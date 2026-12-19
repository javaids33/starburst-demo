"""Resumable driver: every tick advances each active rollout one step. All state lives in Postgres."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .service import RolloutEngine

log = logging.getLogger("starkey.catalog_rollout")
POLL_S = 5.0


async def tick(ctx: Any) -> int:
    engine = RolloutEngine(ctx)
    ids = await engine.active_ids()
    for rid in ids:
        try:
            await engine.step(rid)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("catalog rollout %s step failed; will retry", rid)
    return len(ids)


async def run(ctx: Any) -> None:
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("catalog_rollout tick failed")
        await asyncio.sleep(POLL_S)
