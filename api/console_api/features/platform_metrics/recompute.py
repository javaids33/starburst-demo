# ruff: noqa: E501
"""Rebuild every event-derived rollup from scratch (POST /recompute, admin).

Rollups are additive, so test data that was counted before it was cleaned up (events marked internal afterwards) stays
in them. This clears the rollups for the whole span query_events still holds, resets the watermarks and re-reads every
event through `rollup.aggregate`, which skips internal events, test users, test sources and test objects. Older rollup
rows (past event retention) cannot be replayed; test users' and test objects' rows are deleted from them by name.

Capacity samples, resource groups, the grant audit trail (minus test subjects) and seeded history are not event
derived and are left alone. Cost hours are re-derived (cost_model_query without internal and test queries)."""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core import watermark

from . import apilog, capacity, testdata, worker

LOCK = asyncio.Lock()  # the worker takes it per tick, so a rebuild never interleaves with a roll-up
HOURLY_TABLES = ("platform_metrics_hourly", "platform_metrics_errors", "platform_metrics_hist", "platform_metrics_groups",
                 "platform_metrics_tables", "platform_metrics_internal")


async def purge_test_rows(db: Any) -> dict[str, int]:
    """Delete test users', test objects' and test teams' rows from derived tables (all time)."""
    u, s, t = testdata.USER_RE, testdata.SEG_RE, testdata.TEAM_RE
    out = {
        "hourly": await db.execute("DELETE FROM platform_metrics_hourly WHERE user_name ~* %s", u),
        "tables": await db.execute("DELETE FROM platform_metrics_tables WHERE user_name ~* %s OR fqn ~* %s", u, s),
        "denials": await db.execute("DELETE FROM platform_metrics_denials WHERE user_name ~* %s", u),
        "memory": await db.execute("DELETE FROM platform_metrics_memory WHERE user_name ~* %s", u),
        "api": await db.execute("DELETE FROM platform_metrics_api WHERE user_name ~* %s", u),
        "fingerprints": await db.execute(
            "DELETE FROM platform_metrics_fingerprints WHERE cardinality(users) > 0 "
            "AND NOT EXISTS (SELECT 1 FROM unnest(users) x WHERE x !~* %s)", u),
        "audit": await db.execute(
            "DELETE FROM platform_metrics_audit WHERE subject ~* %s OR detail->>'team' ~* %s OR detail->>'schema' ~* %s "
            "OR detail->>'pattern' ~* %s", u, t, testdata.NAME_RE, u),
    }
    return {k: v for k, v in out.items() if v}


async def recompute(ctx: Any) -> dict[str, Any]:
    db = ctx.db
    async with LOCK:
        cutoff = None
        first = await db.fetchval("SELECT min(COALESCE(end_time, create_time)) FROM query_events_completed")
        cleared = 0
        if first is not None:
            cutoff = first.replace(minute=0, second=0, microsecond=0)
            for table in HOURLY_TABLES:
                cleared += await db.execute(f"DELETE FROM {table} WHERE hour >= %s", cutoff)
            cleared += await db.execute("DELETE FROM platform_metrics_fingerprints WHERE day >= %s", cutoff.date())
            cleared += await db.execute("DELETE FROM platform_metrics_denials WHERE ts >= %s", cutoff)
            cleared += await db.execute("DELETE FROM platform_metrics_memory WHERE ts >= %s", cutoff)
        await apilog.reset(db)
        purged = await purge_test_rows(db)
        await watermark.reset(ctx, worker.CONSUMER, 0)
        await watermark.reset(ctx, worker.CONSUMER_INTERNAL, 0)
        events = await worker.consume(ctx, max_batches=10_000)
        internal = await worker.consume_internal(ctx, max_batches=10_000)
        denied = await apilog.flush(db)
        await capacity.refresh_cost(db, full=True)
        return {"cleared_rows": cleared, "purged_test_rows": purged, "events": events, "internal_events": internal,
                "api_denials": denied, "since": cutoff.isoformat() if cutoff else None}
