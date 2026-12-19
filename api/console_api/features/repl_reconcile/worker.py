"""Optional nightly reconcile: jobs flagged nightly get a keys-mode run once per ~day (never applies deletes)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import engine

log = logging.getLogger("console.repl_reconcile")
POLL_S = 900.0
INTERVAL = "23 hours"


async def tick(ctx: Any) -> int:
    rows = await ctx.db.fetch(
        "SELECT s.job_id FROM repl_reconcile_settings s WHERE s.nightly AND NOT EXISTS ("
        f"SELECT 1 FROM repl_reconcile_runs r WHERE r.job_id = s.job_id AND r.ran_at > now() - interval '{INTERVAL}')")
    n = 0
    for r in rows:
        try:
            job = await engine.get_job(ctx, int(r["job_id"]))
            mode = "keys" if job.get("pk_columns") else "counts"
            await engine.reconcile(ctx, job, mode, False, "console")
            n += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("nightly reconcile of job %s failed", r["job_id"])
    return n


async def run(ctx: Any) -> None:
    while True:
        try:
            await tick(ctx)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("repl_reconcile tick failed")
        await asyncio.sleep(POLL_S)
