"""Redeploys active routines: memory-catalog functions vanish when Trino restarts."""

from __future__ import annotations

import asyncio
from typing import Any

from ...core.tags import INTERNAL_SOURCE, console_tags
from . import service

POLL_S = 30.0
STARTUP_RETRY_S = 5.0
STARTUP_ATTEMPTS = 12


async def redeploy_routines(ctx: Any) -> dict[str, str]:
    """Redeploy every deployed routine. Returns {fqname: 'ok' | error message}."""
    rows = await ctx.db.fetch(
        "SELECT * FROM business_logic_assets WHERE kind = 'routine' AND deployed_version IS NOT NULL ORDER BY id")
    out: dict[str, str] = {}
    for a in rows:
        try:
            await service.deploy_asset(ctx, a, check=False)
            out[a["fqname"]] = "ok"
        except Exception as e:  # keep going: one broken routine must not block the rest
            ctx.log.warning("redeploy of routine %s failed: %s", a["fqname"], e)
            out[a["fqname"]] = str(e)
    return out


async def _node_started(ctx: Any) -> str | None:
    res = await ctx.trino.execute(
        "SELECT CAST(max(started) AS varchar) FROM system.runtime.nodes",
        source=INTERNAL_SOURCE,
        client_tags=console_tags(service.FEATURE_ID),
    )
    if res.error is not None or not res.rows:
        return None
    return str(res.rows[0][0])


async def run(ctx: Any) -> None:
    seen: str | None = None
    for _ in range(STARTUP_ATTEMPTS):
        seen = await _node_started(ctx)
        if seen is not None:
            break
        await asyncio.sleep(STARTUP_RETRY_S)
    await redeploy_routines(ctx)
    while True:
        await asyncio.sleep(POLL_S)
        cur = await _node_started(ctx)
        if cur is not None and cur != seen:
            seen = cur
            await redeploy_routines(ctx)
