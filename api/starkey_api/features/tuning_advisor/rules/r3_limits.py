"""R3 limits: EXCEEDED_LOCAL_MEMORY_LIMIT / EXCEEDED_TIME_LIMIT failures."""

from __future__ import annotations

import math
from typing import Any

from . import Finding, Window, change

RULE_ID = "R3"
MIN_FAILURES = 2
GB = 1024**3

PARAMS = {
    "EXCEEDED_LOCAL_MEMORY_LIMIT": "query_max_memory_per_node",
    "EXCEEDED_TIME_LIMIT": "query_max_run_time",
}

AGG_SQL = """
SELECT COALESCE(user_name, 'unknown') AS user_name, error_code, count(*)::int AS n,
       max(peak_user_memory_bytes)::bigint AS peak, max(wall_s) AS wall
  FROM query_events_completed
 WHERE NOT internal AND state = 'FAILED' AND error_code = ANY(%s)
   AND end_time > now() - make_interval(secs => %s)
 GROUP BY 1, 2 HAVING count(*) >= %s
"""
SAMPLE_SQL = """
SELECT query_id, error_code, peak_user_memory_bytes, wall_s FROM query_events_completed
 WHERE NOT internal AND state = 'FAILED' AND error_code = %s AND COALESCE(user_name, 'unknown') = %s
   AND end_time > now() - make_interval(secs => %s)
 ORDER BY end_time DESC LIMIT 5
"""


def suggest_memory(peak: int | None) -> str:
    return f"{max(1, math.ceil((peak or 0) * 2 / GB))}GB"


def suggest_run_time(wall: float | None) -> str:
    return f"{max(1, math.ceil((wall or 0) * 2 / 60))}m"


async def evaluate(ctx: Any, window: Window) -> list[Finding]:
    out: list[Finding] = []
    for r in await ctx.db.fetch(AGG_SQL, list(PARAMS), window.seconds, MIN_FAILURES):
        code, user = r["error_code"], r["user_name"]
        name = PARAMS[code]
        to = suggest_memory(r["peak"]) if name == "query_max_memory_per_node" else suggest_run_time(r["wall"])
        samples = await ctx.db.fetch(SAMPLE_SQL, code, user, window.seconds)
        out.append(
            Finding(
                rule_id=RULE_ID,
                severity="critical" if r["n"] >= 10 else "warning",
                scope_type="session", scope_name=f"{user}/{name}",
                title=f"{r['n']} queries by {user} failed with {code}",
                recommendation=f"Raise {name} to {to} for this user's sessions, or make the queries cheaper.",
                evidence=[
                    {"query_id": s["query_id"], "error_code": s["error_code"],
                     "peak_user_memory_bytes": s["peak_user_memory_bytes"], "wall_s": s["wall_s"]}
                    for s in samples
                ],
                suggested_change=change("session_property", name, "default", to, f"SET SESSION {name} = '{to}'"),
            )
        )
    return out
