"""10s scheduler loop + run.finished consumer (single worker task)."""

from __future__ import annotations

import time
from typing import Any

from . import service

TICK_S = 10.0
PENDING_TTL_S = 120.0
PENDING_MAX = 2000


async def tick_once(ctx: Any, pending: list[tuple[dict[str, Any], float]]) -> None:
    """One scheduler pass: fire due schedules, expire stale fires, retry unmatched run.finished events."""
    try:
        await service.tick(ctx)
    except Exception:
        ctx.log.exception("schedules tick failed")
    try:
        await service.expire_stale(ctx)
    except Exception:
        ctx.log.exception("schedules expire_stale failed")
    try:
        await service.reconcile_orphans(ctx)
    except Exception:
        ctx.log.exception("schedules reconcile_orphans failed")
    if not pending:
        return
    now = time.monotonic()
    pending[:] = [(e, t) for e, t in pending if now - t < PENDING_TTL_S]
    try:
        known = await service.known_run_ids(ctx, [str(e.get("run_id")) for e, _ in pending])
        keep = []
        for e, t in pending:
            if str(e.get("run_id")) in known and await service.handle_finished(ctx, e):
                continue
            keep.append((e, t))
        pending[:] = keep
    except Exception:
        ctx.log.exception("schedules pending retry failed")


async def run(ctx: Any, tick_s: float = TICK_S) -> None:
    sub = ctx.bus.subscribe("run.finished")
    pending: list[tuple[dict[str, Any], float]] = []
    next_tick = 0.0
    try:
        while True:
            timeout = max(0.05, next_tick - time.monotonic())
            try:
                evt = await sub.get(timeout)
            except TimeoutError:
                evt = None
            if evt is not None:
                try:
                    if not await service.handle_finished(ctx, evt) and len(pending) < PENDING_MAX:
                        pending.append((evt, time.monotonic()))
                except Exception:
                    ctx.log.exception("schedules run.finished handling failed")
            if time.monotonic() >= next_tick:
                await tick_once(ctx, pending)
                next_tick = time.monotonic() + tick_s
    finally:
        sub.close()
