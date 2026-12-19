"""R2 spill: users whose queries spill to disk; suggest raising query_max_memory_per_node."""

from __future__ import annotations

import math
from typing import Any

from . import Finding, Window, change

RULE_ID = "R2"
MIN_SPILLED_QUERIES = 3
GB = 1024**3
CRITICAL_SPILL_BYTES = 50 * GB

AGG_SQL = """
SELECT COALESCE(user_name, 'unknown') AS user_name, count(*)::int AS n,
       sum(spilled_bytes)::bigint AS spilled, max(peak_user_memory_bytes)::bigint AS peak
  FROM query_events_completed
 WHERE NOT internal AND spilled_bytes > 0 AND end_time > now() - make_interval(secs => %s)
 GROUP BY 1 HAVING count(*) >= %s
"""
SAMPLE_SQL = """
SELECT query_id, spilled_bytes, peak_user_memory_bytes FROM query_events_completed
 WHERE NOT internal AND spilled_bytes > 0 AND COALESCE(user_name, 'unknown') = %s
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY spilled_bytes DESC LIMIT 5
"""


def suggest_gb(peak_bytes: int | None) -> int:
    """Headroom of 25% over the biggest observed per-query memory, at least 1GB."""
    return max(1, math.ceil((peak_bytes or 0) * 1.25 / GB))


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    for r in await ctx.db.fetch(AGG_SQL, window.seconds, MIN_SPILLED_QUERIES):
        spilled = int(r["spilled"] or 0)
        to = f"{suggest_gb(r['peak'])}GB"
        samples = await ctx.db.fetch(SAMPLE_SQL, r["user_name"], window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="critical" if spilled >= CRITICAL_SPILL_BYTES else "warning",
                scope_type="session", scope_name=r["user_name"],
                title=f"{r['n']} queries by {r['user_name']} spilled {spilled / GB:.1f} GB to disk",
                recommendation=(
                    f"Spilling is slow. Raise query_max_memory_per_node to {to} for these sessions "
                    "(check the worker heap has room first)."
                ),
                evidence=[
                    {"query_id": s["query_id"], "spilled_bytes": s["spilled_bytes"],
                     "peak_user_memory_bytes": s["peak_user_memory_bytes"]}
                    for s in samples
                ],
                suggested_change=change(
                    "session_property", "query_max_memory_per_node", "default", to,
                    f"SET SESSION query_max_memory_per_node = '{to}'",
                ),
            )
        )
    return out
