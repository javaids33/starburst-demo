"""R5 small files: Iceberg tables with average data file (`$files`) < 32MB -> optimize + target_max_file_size."""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core import sqlsafe

from . import Finding, Window, change

RULE_ID = "R5"
MB = 1024**2
AVG_FILE_BYTES = 32 * MB
MIN_FILES = 20
MIN_QUERIES = 3
# Trino metadata probes are cheap and run concurrently, so inspect many tables: ranking by query count with a
# tiny cap hid fragmented but moderately used tables behind busier ones.
MAX_TABLES = 200
CONCURRENCY = 8

TABLES_SQL = """
SELECT t AS table_fqn, count(*)::int AS n
  FROM query_events_completed, unnest(tables) AS t
 WHERE NOT internal AND state = 'FINISHED' AND end_time > now() - make_interval(secs => %s)
 GROUP BY t HAVING count(*) >= %s
 ORDER BY count(*) DESC LIMIT %s
"""
SAMPLE_SQL = """
SELECT query_id, wall_s FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND %s = ANY(tables)
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY wall_s DESC LIMIT 5
"""


async def file_stats(ctx: Any, table_fqn: str) -> tuple[int, float] | None:
    """(file count, average bytes) from `$files`; None when the table is not Iceberg or unreadable."""
    parts = sqlsafe.split_fqn(table_fqn)
    if len(parts) != 3:
        return None
    try:
        ref = sqlsafe.meta_table(parts[0], parts[1], parts[2], "files")
        res = await ctx.trino.execute(
            f"SELECT count(*), avg(file_size_in_bytes) FROM {ref}", source="console-tuning_advisor", timeout_s=30
        )
    except Exception:
        return None
    if res.error or not res.rows or not res.rows[0][0] or res.rows[0][1] is None:
        return None
    return int(res.rows[0][0]), float(res.rows[0][1])


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    rows = await ctx.db.fetch(TABLES_SQL, window.seconds, MIN_QUERIES, MAX_TABLES)
    sem = asyncio.Semaphore(CONCURRENCY)

    async def probe(tbl: str) -> tuple[int, float] | None:
        async with sem:
            return await file_stats(ctx, tbl)

    all_stats = await asyncio.gather(*(probe(r["table_fqn"]) for r in rows))
    for r, stats in zip(rows, all_stats, strict=True):
        tbl = r["table_fqn"]
        if stats is None:
            continue
        files, avg = stats
        if files < MIN_FILES or avg >= AVG_FILE_BYTES:
            continue
        parts = sqlsafe.split_fqn(tbl)
        sql = f"ALTER TABLE {sqlsafe.qualified(*parts)} EXECUTE optimize"
        samples = await ctx.db.fetch(SAMPLE_SQL, tbl, window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="critical" if avg < 4 * MB and files >= 500 else "warning",
                scope_type="table", scope_name=tbl,
                title=f"{tbl} has {files} data files averaging {avg / MB:.1f}MB (< 32MB)",
                recommendation=(
                    "Compact small files with EXECUTE optimize, and write larger files going forward by setting "
                    "the iceberg.target-max-file-size catalog property (or the target_max_file_size session "
                    "property) to 128MB."
                ),
                evidence=[
                    {"query_id": s["query_id"], "wall_s": s["wall_s"], "files": files, "avg_file_bytes": int(avg)}
                    for s in samples
                ],
                suggested_change=change("sql", "optimize", f"{avg / MB:.1f}MB", "128MB", sql),
            )
        )
    return out
