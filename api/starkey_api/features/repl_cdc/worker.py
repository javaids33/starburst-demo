"""Background poller: every STARKEY_CDC_POLL_S (10s) each enabled job gets one tick (advisory-locked per job)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import config, engine, service

log = logging.getLogger("starkey.repl_cdc")


async def run(ctx: Any) -> None:
    cfg = config.load()
    try:
        n = await engine.reconcile_orphans(ctx)
        if n:
            log.info("repl_cdc: closed %d interrupted run(s)", n)
    except Exception:  # noqa: BLE001
        log.exception("repl_cdc: reconcile_orphans failed")
    while True:
        try:
            jobs = await service.enabled_jobs(ctx)
            due = [j["id"] for j in jobs if engine.due(j["id"])]
            if due:
                await asyncio.gather(*(engine.tick(ctx, cfg, jid) for jid in due))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("repl_cdc: poll loop error")
        await asyncio.sleep(cfg.poll_s)
