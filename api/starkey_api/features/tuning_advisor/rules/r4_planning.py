"""R4 planning: planning > 20% of wall on Iceberg tables with many manifests (live $manifests count)."""

from __future__ import annotations

from typing import Any

from starkey_api.core import sqlsafe

from . import Finding, Window, change

RULE_ID = "R4"
PLANNING_FRAC = 0.20
MIN_QUERIES = 5
MANIFEST_THRESHOLD = 100
MAX_TABLES = 10

AGG_SQL = """
SELECT t AS table_fqn, count(*)::int AS n, sum(planning_s) AS planning, sum(wall_s) AS wall
  FROM query_events_completed, unnest(tables) AS t
 WHERE NOT internal AND state = 'FINISHED' AND wall_s > 0 AND planning_s IS NOT NULL
   AND end_time > now() - make_interval(secs => %s)
 GROUP BY t HAVING count(*) >= %s AND sum(planning_s) / sum(wall_s) > %s
 ORDER BY sum(planning_s) DESC LIMIT %s
"""
SAMPLE_SQL = """
SELECT query_id, planning_s, wall_s FROM query_events_completed
 WHERE NOT internal AND state = 'FINISHED' AND wall_s > 0 AND %s = ANY(tables)
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY planning_s DESC LIMIT 5
"""


async def manifest_count(ctx: Any, table_fqn: str) -> int | None:
    """Live `$manifests` row count; None when the table is not Iceberg or unreadable."""
    parts = sqlsafe.split_fqn(table_fqn)
    if len(parts) != 3:
        return None
    try:
        ref = sqlsafe.meta_table(parts[0], parts[1], parts[2], "manifests")
        res = await ctx.trino.execute(f"SELECT count(*) FROM {ref}", source="starkey-tuning_advisor", timeout_s=30)
    except Exception:
        return None
    if res.error or not res.rows:
        return None
    return int(res.rows[0][0])


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    rows = await ctx.db.fetch(AGG_SQL, window.seconds, MIN_QUERIES, PLANNING_FRAC, MAX_TABLES)
    for r in rows:
        tbl = r["table_fqn"]
        manifests = await manifest_count(ctx, tbl)
        if manifests is None or manifests <= MANIFEST_THRESHOLD:
            continue
        parts = sqlsafe.split_fqn(tbl)
        sql = f"ALTER TABLE {sqlsafe.qualified(*parts)} EXECUTE optimize"
        frac = float(r["planning"]) / float(r["wall"])
        samples = await ctx.db.fetch(SAMPLE_SQL, tbl, window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="critical" if frac > 0.5 or manifests > 1000 else "warning",
                scope_type="table", scope_name=tbl,
                title=f"Planning is {frac:.0%} of wall time on {tbl} ({manifests} manifests)",
                recommendation="Compact the table so planning reads fewer manifest files (EXECUTE optimize).",
                evidence=[
                    {"query_id": s["query_id"], "planning_s": s["planning_s"], "wall_s": s["wall_s"],
                     "manifests": manifests}
                    for s in samples
                ],
                suggested_change=change("sql", "optimize", manifests, None, sql),
            )
        )
    return out
