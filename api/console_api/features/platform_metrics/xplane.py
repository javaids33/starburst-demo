# ruff: noqa: E501
"""Cross-plane metrics: cost per resource group by hour, denied-then-retried, queue and failures over cluster load."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import hist, qplane, testdata
from .common import iso, label, num, optional, ratio

TOP_GROUPS = 6


# ------------------------------------------------------------------------------------------ cost by group and hour
def shape_cost_hours(rows: list[dict[str, Any]], bucket: str = "hour") -> dict[str, Any]:
    totals: dict[str, float] = defaultdict(float)
    for r in rows:
        totals[r["resource_group"]] += float(r["cost_usd"])
    top = [g for g, _ in sorted(totals.items(), key=lambda kv: -kv[1])[:TOP_GROUPS]]
    by: dict[str, dict[str, Any]] = {}
    for r in rows:
        t = label(r["hour"], "hour")
        row = by.setdefault(t, {"t": t, "other": 0.0, **dict.fromkeys(top, 0.0)})
        g = r["resource_group"] if r["resource_group"] in top else "other"
        row[g] = round(row[g] + float(r["cost_usd"]), 6)
    return {"series": [by[k] for k in sorted(by)], "groups": top + (["other"] if len(totals) > len(top) else []),
            "totals": [{"resource_group": g, "cost_usd": num(v, 4)} for g, v in sorted(totals.items(), key=lambda kv: -kv[1])],
            "total_usd": num(sum(totals.values()), 4)}


async def cost_by_rg_hour(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT hour, resource_group, cost_usd FROM platform_metrics_cost WHERE hour >= %s ORDER BY hour", since)
    return shape_cost_hours(rows)


# ------------------------------------------------------------------------------------------ denied, then retried
RETRY_SQL = """
SELECT d.query_id, d.ts, d.user_name, d.error_code, d.tables, d.fingerprint, r.n, r.first_at, r.ok, r.ok_at
FROM platform_metrics_denials d
LEFT JOIN LATERAL (
    SELECT count(*) AS n, min(q.end_time) AS first_at, bool_or(q.state = 'FINISHED' AND q.error_code IS NULL) AS ok,
           min(q.end_time) FILTER (WHERE q.state = 'FINISHED' AND q.error_code IS NULL) AS ok_at
    FROM query_events q
    WHERE q.user_name = d.user_name AND q.query_id <> d.query_id AND NOT q.internal
      AND q.end_time > d.ts AND q.end_time <= d.ts + make_interval(mins => %s)
      AND (q.fingerprint = d.fingerprint OR q.tables && d.tables)
) r ON r.n > 0
WHERE d.ts >= %s AND d.user_name !~* %s ORDER BY d.ts DESC LIMIT 200
"""

# A denied API request (core_access_events) is "retried" by the same user repeating the same method and path inside the
# window; it succeeded when one of those repeats was a 2xx (the middleware keeps successful writes of recently denied users).
API_RETRY_SQL = """
SELECT 'api-' || d.id AS query_id, d.ts, d.user_name, d.status, d.method, d.path, r.n, r.first_at, r.ok, r.ok_at
FROM core_access_events d
LEFT JOIN LATERAL (
    SELECT count(*) AS n, min(e.ts) AS first_at, bool_or(NOT e.denied) AS ok, min(e.ts) FILTER (WHERE NOT e.denied) AS ok_at
    FROM core_access_events e
    WHERE e.user_name = d.user_name AND e.id <> d.id AND e.method = d.method AND e.path = d.path
      AND e.ts > d.ts AND e.ts <= d.ts + make_interval(mins => %s)
) r ON r.n > 0
WHERE d.denied AND d.ts >= %s AND d.user_name !~* %s ORDER BY d.ts DESC LIMIT 200
"""


def shape_retries(rows: list[dict[str, Any]], window_min: int) -> dict[str, Any]:
    out = []
    for r in rows:
        retried = bool(r.get("n"))
        api = r.get("method") is not None
        out.append({"query_id": r["query_id"], "ts": iso(r["ts"]), "user": r["user_name"], "kind": "api" if api else "query",
                    "tables": [f"{r['method']} {r['path']} ({r['status']})"] if api else list(r["tables"] or [])[:3],
                    "retried": retried, "retries": int(r.get("n") or 0), "retry_after_s": round((r["first_at"] - r["ts"]).total_seconds(), 1) if retried else None,
                    "succeeded": bool(r.get("ok")) if retried else None,
                    "success_after_s": round((r["ok_at"] - r["ts"]).total_seconds(), 1) if r.get("ok_at") else None})
    retried = [x for x in out if x["retried"]]
    waits = sorted(x["retry_after_s"] for x in retried)
    denied_users = {x["user"] for x in out}
    retried_users = {x["user"] for x in retried}
    ok_users = {x["user"] for x in retried if x["succeeded"]}
    return {"window_minutes": window_min, "denied": len(out), "retried": len(retried), "retried_ok": sum(1 for x in retried if x["succeeded"]),
            "retry_rate": ratio(len(retried), len(out)), "median_retry_s": waits[len(waits) // 2] if waits else None,
            "users_denied": len(denied_users), "users_retried": len(retried_users), "users_retried_ok": len(ok_users),
            "api_denied": sum(1 for x in out if x["kind"] == "api"), "rows": out[:50]}


async def denied_retries(ctx: Any, since: Any, bucket: str, retry_minutes: int = 30, **_: Any) -> dict[str, Any]:
    mins = int(retry_minutes)
    api = await optional(ctx.db.fetch(API_RETRY_SQL, mins, since, testdata.USER_RE), [])
    rows = await ctx.db.fetch(RETRY_SQL, mins, since, testdata.USER_RE)
    merged = sorted([*rows, *api], key=lambda r: r["ts"], reverse=True)
    return shape_retries(merged, mins)


# ------------------------------------------------------------------------------------------ queue + failures over load
def shape_overlay(hourly: list[dict[str, Any]], hists: list[dict[str, Any]], cap: list[dict[str, Any]]) -> dict[str, Any]:
    per_h: dict[Any, dict[int, int]] = defaultdict(dict)
    for r in hists:
        per_h[r["hour"]][int(r["bucket"])] = int(r["n"])
    caps = {r["hour"]: r for r in cap}
    series, seeded = [], 0
    for r in hourly:
        c = caps.get(r["hour"])
        sim = bool(c and c["simulated"])
        seeded += 1 if sim else 0
        series.append({"t": label(r["hour"], "hour"), "queries": int(r["queries"]), "failed": int(r["failed"]),
                       "queue_p95_s": hist.quantile(per_h.get(r["hour"], {}), 0.95),
                       "cpu_pct": None if not c or c["cpu_avg"] is None else round(100 * c["cpu_avg"], 1),
                       "running": None if not c else c["running_avg"], "cluster_queued": None if not c else c["queued_avg"],
                       "nodes": None if not c else c["nodes_max"], "simulated": sim})
    covered = sum(1 for s in series if s["cpu_pct"] is not None)
    return {"series": series, "hours": len(series), "hours_with_cluster_load": covered, "seeded": seeded > 0, "seeded_hours": seeded,
            "note": "cluster load in seeded hours is simulated, not live" if seeded else None}


async def queue_vs_load(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    hourly = await ctx.db.fetch("SELECT hour, sum(queries) AS queries, sum(failed) AS failed FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 ORDER BY 1", since)
    hists = await ctx.db.fetch("SELECT hour, bucket, n FROM platform_metrics_hist WHERE metric = 'queue' AND hour >= %s", since)
    cap = await ctx.db.fetch("SELECT hour, cpu_avg, running_avg, queued_avg, nodes_max, simulated FROM platform_metrics_capacity WHERE hour >= %s", since)
    return shape_overlay(hourly, hists, cap)


METRIC_FUNCS = {"cost_by_rg_hour": cost_by_rg_hour, "denied_retries": denied_retries, "queue_vs_load": queue_vs_load}


async def cross_plane(ctx: Any, days: float = 7, retry_minutes: int = 30) -> dict[str, Any]:
    return await qplane.build(ctx, METRIC_FUNCS, "cross", days, retry_minutes=retry_minutes)


