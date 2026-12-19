"""Applies scheduled releases whose window has passed when the schedules feature did not (or is not installed),
and fails releases stuck in 'applying' after an API restart."""

from __future__ import annotations

import asyncio
from typing import Any

from .service import ReleaseService, StateError

TICK_S = 20.0


async def tick(ctx: Any) -> None:
    svc = ReleaseService(ctx)
    for rid in await svc.due_for_worker():
        try:
            await svc.start_apply(rid, None, trigger="worker")
        except StateError:
            continue  # claimed by the schedule fire first
        except Exception:
            ctx.log.exception("releases: worker could not apply release %s", rid)
    await svc.fail_orphans()


async def run(ctx: Any) -> None:
    while True:
        try:
            await tick(ctx)
        except Exception:
            ctx.log.exception("releases worker tick failed")
        await asyncio.sleep(TICK_S)
