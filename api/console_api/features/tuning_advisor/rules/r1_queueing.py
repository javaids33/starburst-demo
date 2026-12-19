"""R1 queueing: per resource group, p95 queued > 5s or > 5% of queries queued > 30s."""

from __future__ import annotations

from typing import Any

from . import Finding, Window, change

RULE_ID = "R1"
P95_S = 5.0
LONG_QUEUE_S = 30.0
LONG_QUEUE_FRAC = 0.05
MIN_QUERIES = 10

AGG_SQL = """
SELECT COALESCE(resource_group, 'unknown') AS rg, count(*)::int AS n,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY queued_s) AS p95,
       (count(*) FILTER (WHERE queued_s > %s))::float / count(*) AS frac_long
  FROM query_events_completed
 WHERE NOT internal AND queued_s IS NOT NULL AND end_time > now() - make_interval(secs => %s)
 GROUP BY 1 HAVING count(*) >= %s
"""
SAMPLE_SQL = """
SELECT query_id, queued_s FROM query_events_completed
 WHERE NOT internal AND queued_s IS NOT NULL AND COALESCE(resource_group, 'unknown') = %s
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY queued_s DESC LIMIT 5
"""


async def _rg_installed(ctx: Any) -> bool:
    try:
        return bool(await ctx.db.fetchval("SELECT to_regclass('trino_rg.resource_groups') IS NOT NULL"))
    except Exception:
        return False


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    rg_ok = await _rg_installed(ctx)
    for r in await ctx.db.fetch(AGG_SQL, LONG_QUEUE_S, window.seconds, MIN_QUERIES):
        p95 = float(r["p95"] or 0.0)
        frac = float(r["frac_long"] or 0.0)
        if not (p95 > P95_S or frac > LONG_QUEUE_FRAC):
            continue
        rg = r["rg"]
        samples = await ctx.db.fetch(SAMPLE_SQL, rg, window.seconds)
        sev = "critical" if (p95 > 60 or frac > 0.25) else "warning"
        rec = (
            "Raise hardConcurrencyLimit / maxQueued for this resource group, or route heavy users to their own group."
            if rg_ok
            else "Queries wait for admission. Install the resource_groups feature to manage concurrency limits, "
            "or add worker capacity."
        )
        out.append(
            Finding(
                rule_id=RULE_ID, severity=sev, scope_type="resource_group", scope_name=rg,
                title=f"Queries queue in resource group {rg} (p95 {p95:.1f}s, {frac:.0%} over {LONG_QUEUE_S:.0f}s)",
                recommendation=rec,
                evidence=[{"query_id": x["query_id"], "queued_s": x["queued_s"]} for x in samples],
                suggested_change=change("resource_group", rg),
            )
        )
    return out
