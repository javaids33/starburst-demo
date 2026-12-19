"""R8 snapshots: Iceberg tables with more than 100 snapshots -> expire_snapshots with retention >= 7d."""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core import sqlsafe

from . import Finding, Window, change

RULE_ID = "R8"
SNAPSHOT_THRESHOLD = 100
RETENTION = "7d"
MAX_TABLES = 200  # metadata probes are cheap and concurrent; see r5_small_files
CONCURRENCY = 8

TABLES_SQL = """
SELECT t AS table_fqn, count(*)::int AS n
  FROM query_events_completed, unnest(tables) AS t
 WHERE NOT internal AND state = 'FINISHED' AND end_time > now() - make_interval(secs => %s)
 GROUP BY t ORDER BY count(*) DESC LIMIT %s
"""
SAMPLE_SQL = """
SELECT query_id, query_type, wall_s FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND (%s = ANY(tables) OR output_table = %s)
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY end_time DESC LIMIT 5
"""


async def snapshot_count(ctx: Any, table_fqn: str) -> int | None:
    parts = sqlsafe.split_fqn(table_fqn)
    if len(parts) != 3:
        return None
    try:
        ref = sqlsafe.meta_table(parts[0], parts[1], parts[2], "snapshots")
        res = await ctx.trino.execute(f"SELECT count(*) FROM {ref}", source="console-tuning_advisor", timeout_s=30)
    except Exception:
        return None
    if res.error or not res.rows:
        return None
    return int(res.rows[0][0])


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    rows = await ctx.db.fetch(TABLES_SQL, window.seconds, MAX_TABLES)
    sem = asyncio.Semaphore(CONCURRENCY)

    async def probe(tbl: str) -> int | None:
        async with sem:
            return await snapshot_count(ctx, tbl)

    counts = await asyncio.gather(*(probe(r["table_fqn"]) for r in rows))
    for r, count in zip(rows, counts, strict=True):
        tbl = r["table_fqn"]
        if count is None or count <= SNAPSHOT_THRESHOLD:
            continue
        parts = sqlsafe.split_fqn(tbl)
        sql = f"ALTER TABLE {sqlsafe.qualified(*parts)} EXECUTE expire_snapshots(retention_threshold => '{RETENTION}')"
        samples = await ctx.db.fetch(SAMPLE_SQL, tbl, tbl, window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="critical" if count > 1000 else "warning",
                scope_type="table", scope_name=tbl,
                title=f"{tbl} has {count} snapshots",
                recommendation=(
                    f"Expire old snapshots (retention {RETENTION} or longer) to shrink metadata and speed up "
                    "planning; follow with remove_orphan_files. Keep at least 7d so time travel and concurrent "
                    "readers are not affected."
                ),
                evidence=[
                    {"query_id": s["query_id"], "query_type": s["query_type"], "snapshots": count}
                    for s in samples
                ],
                suggested_change=change("sql", "expire_snapshots", count, RETENTION, sql),
            )
        )
    return out
