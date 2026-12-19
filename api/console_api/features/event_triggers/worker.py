"""Event consumer pass every 5s; snapshot poll every 30s."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from . import service

TICK_S = 5.0
POLL_S = 30.0


async def run(ctx: Any, tick_s: float = TICK_S, poll_s: float = POLL_S) -> None:
    next_poll = 0.0
    while True:
        poll = time.monotonic() >= next_poll
        if poll:
            next_poll = time.monotonic() + poll_s
        try:
            await service.tick(ctx, poll)
        except asyncio.CancelledError:
            raise
        except Exception:
            ctx.log.exception("event_triggers tick failed")
        await asyncio.sleep(tick_s)
