"""Worker: debounce tag.changed per fqn (30s), then export that object's COMMENT tail when enabled."""

from __future__ import annotations

import asyncio
import logging
import time

from .service import CommentSync, tail_key_for_event

log = logging.getLogger("starkey.gov_comment_sync")

DEBOUNCE_S = 30.0


async def flush(svc: CommentSync, pending: dict[str, tuple[float, set[str]]], now: float) -> int:
    n = 0
    for fqn in [f for f, (due, _) in pending.items() if due <= now]:
        _, keys = pending.pop(fqn)
        try:
            await svc.export_fqn(fqn, removed=keys)
            n += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("comment export failed for %s", fqn)
    return n


async def run(ctx, debounce_s: float = DEBOUNCE_S) -> None:  # noqa: ANN001
    svc = CommentSync(ctx)
    pending: dict[str, tuple[float, set[str]]] = {}
    async with ctx.bus.subscribe("tag.changed") as sub:
        while True:
            timeout = 1.0 if pending else None
            try:
                evt = await sub.get(timeout)
                fqn, key = evt.get("fqn"), evt.get("key")
                if fqn and key:
                    keys = pending.get(fqn, (0.0, set()))[1] | {tail_key_for_event(key)}
                    pending[fqn] = (time.monotonic() + debounce_s, keys)
            except TimeoutError:
                pass
            await flush(svc, pending, time.monotonic())
