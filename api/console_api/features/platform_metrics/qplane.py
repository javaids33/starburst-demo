# ruff: noqa: E501
"""Query-plane metrics (all reads over the hourly rollups; no scan of query_events)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import catalog, hist
from .client import major, tool_family
from .common import H, bucket_of, clamp_days, iso, label, num, optional, ratio, reduce_by, since_of, team_map

MB = 1024 * 1024
TOP = 15


# ------------------------------------------------------------------------------------------ 1. failure rate
def shape_failure(rows: list[dict[str, Any]], errors: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    series, tot = [], defaultdict(float)
    for r in rows:
        q, c = float(r["queries"]), float(r["canceled"])
        series.append({"t": label(r["t"], bucket), "queries": int(q), "failed": int(r["failed"]), "canceled": int(c),
                       "rate": ratio(r["failed"], q - c) or 0.0})
        for k in ("queries", "failed", "canceled", "user_errors", "system_errors", "denied"):
            tot[k] += float(r[k])
    return {"series": series, "totals": {**{k: int(v) for k, v in tot.items()}, "rate": ratio(tot["failed"], tot["queries"] - tot["canceled"]) or 0.0},
            "top_errors": [{"error_code": e["error_code"], "error_type": e["error_type"], "n": int(e["n"])} for e in errors]}


async def failure_rate(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        f"SELECT date_trunc('{bucket}', {H}) AS t, sum(queries) AS queries, sum(failed) AS failed, sum(canceled) AS canceled, "
        "sum(user_errors) AS user_errors, sum(system_errors) AS system_errors, sum(denied) AS denied "
        "FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 ORDER BY 1", since)
    errors = await ctx.db.fetch(
        "SELECT error_code, error_type, sum(n) AS n FROM platform_metrics_errors WHERE hour >= %s "
        "AND error_code <> 'USER_CANCELED' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10", since)
    return shape_failure(rows, errors, bucket)


# ------------------------------------------------------------------------------------------ 2. queue wait
def shape_percentiles(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    per: dict[Any, dict[int, int]] = defaultdict(dict)
    overall: dict[int, int] = defaultdict(int)
    for r in rows:
        per[r["t"]][int(r["bucket"])] = int(r["n"])
        overall[int(r["bucket"])] += int(r["n"])
    series = [{"t": label(t, bucket), "p50": hist.quantile(c, 0.5), "p95": hist.quantile(c, 0.95), "p99": hist.quantile(c, 0.99),
               "n": sum(c.values())} for t, c in sorted(per.items())]
    return {"series": series, "overall": {"p50": hist.quantile(overall, 0.5), "p95": hist.quantile(overall, 0.95),
                                          "p99": hist.quantile(overall, 0.99), "n": sum(overall.values())},
            "resolution": "log buckets (1 ms to 1 h)"}


async def _hist(ctx: Any, metric: str, since: Any, bucket: str) -> list[dict[str, Any]]:
    return await ctx.db.fetch(
        f"SELECT date_trunc('{bucket}', {H}) AS t, bucket, sum(n) AS n FROM platform_metrics_hist "
        "WHERE metric = %s AND hour >= %s GROUP BY 1, 2", metric, since)


async def queue_wait(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    return shape_percentiles(await _hist(ctx, "queue", since, bucket), bucket)


# ------------------------------------------------------------------------------------------ 3. planning vs execution
def shape_plan_exec(rows: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    series, t = [], defaultdict(float)
    for r in rows:
        q = float(r["queries"]) or 1.0
        series.append({"t": label(r["t"], bucket), "queued_s": round(r["queued_s"] / q, 4), "planning_s": round((r["analysis_s"] + r["planning_s"]) / q, 4),
                       "execution_s": round(r["execution_s"] / q, 4)})
        for k in ("queries", "queued_s", "analysis_s", "planning_s", "execution_s"):
            t[k] += float(r[k])
    q = t["queries"] or 1.0
    plan = (t["analysis_s"] + t["planning_s"]) / q
    ex = t["execution_s"] / q
    return {"series": series, "overall": {"queued_s": round(t["queued_s"] / q, 4), "planning_s": round(plan, 4), "execution_s": round(ex, 4),
                                          "planning_share": ratio(plan, plan + ex)}}


async def plan_vs_exec(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        f"SELECT date_trunc('{bucket}', {H}) AS t, sum(queries) AS queries, sum(queued_s) AS queued_s, sum(analysis_s) AS analysis_s, "
        "sum(planning_s) AS planning_s, sum(execution_s) AS execution_s FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 ORDER BY 1", since)
    return shape_plan_exec(rows, bucket)


# ------------------------------------------------------------------------------------------ 4. cost by dim
def shape_cost(rows: list[dict[str, Any]], dim: str) -> dict[str, Any]:
    total_cpu = sum(r["cpu_s"] for r in rows) or 1.0
    total_scan = sum(r["scan_bytes"] for r in rows) or 1
    out = [{"key": r["key"], "queries": int(r["queries"]), "cpu_s": num(r["cpu_s"], 1), "cpu_hours": num(r["cpu_s"] / 3600, 3),
            "scan_bytes": int(r["scan_bytes"]), "cpu_share": num(r["cpu_s"] / total_cpu, 4), "scan_share": num(r["scan_bytes"] / total_scan, 4),
            "members": r.get("members")} for r in sorted(rows, key=lambda r: -r["cpu_s"])[:25]]
    return {"dim": dim, "rows": out, "total_cpu_s": num(total_cpu, 1), "total_scan_bytes": int(total_scan)}


async def cost_by_dim(ctx: Any, since: Any, bucket: str, dim: str = "user", **_: Any) -> dict[str, Any]:
    if dim == "group":
        rows = await ctx.db.fetch(
            "SELECT grp AS key, sum(queries) AS queries, sum(cpu_s) AS cpu_s, sum(scan_bytes) AS scan_bytes "
            "FROM platform_metrics_groups WHERE hour >= %s GROUP BY 1", since)
        return shape_cost(rows, "group")
    rows = await ctx.db.fetch(
        "SELECT user_name, sum(queries) AS queries, sum(cpu_s) AS cpu_s, sum(scan_bytes) AS scan_bytes "
        "FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1", since)
    if dim == "team":
        tm = await team_map(ctx, [r["user_name"] for r in rows])
        return shape_cost(reduce_by(rows, lambda r: tm.get(r["user_name"], "Unassigned"), ("queries", "cpu_s", "scan_bytes")), "team")
    return shape_cost([{**r, "key": r["user_name"], "members": 1} for r in rows], "user")


# ------------------------------------------------------------------------------------------ 5. scan efficiency
def shape_scan(by_user: list[dict[str, Any]], by_tool: list[dict[str, Any]]) -> dict[str, Any]:
    def fmt(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = [{"key": r["key"], "queries": int(r["queries"]), "scan_bytes": int(r["scan_bytes"]), "scan_rows": int(r["scan_rows"]),
                "out_rows": int(r["out_rows"]), "bytes_per_row_returned": ratio(r["scan_bytes"], max(r["out_rows"], 1)),
                "rows_scanned_per_row_returned": ratio(r["scan_rows"], max(r["out_rows"], 1))} for r in rows]
        return sorted(out, key=lambda x: -(x["bytes_per_row_returned"] or 0))[:TOP]
    all_b = sum(r["scan_bytes"] for r in by_user)
    all_o = sum(r["out_rows"] for r in by_user)
    return {"by_user": fmt(by_user), "by_tool": fmt(by_tool), "overall_bytes_per_row_returned": ratio(all_b, max(all_o, 1))}


async def scan_efficiency(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    cols = "sum(queries) AS queries, sum(scan_bytes) AS scan_bytes, sum(scan_rows) AS scan_rows, sum(out_rows) AS out_rows"
    by_user = await ctx.db.fetch(f"SELECT user_name AS key, {cols} FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 HAVING sum(scan_bytes) > 0", since)
    tools = await ctx.db.fetch(f"SELECT tool AS key, {cols} FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 HAVING sum(scan_bytes) > 0", since)
    folded = reduce_by(tools, lambda r: tool_family(r["key"]), ("queries", "scan_bytes", "scan_rows", "out_rows"))
    return shape_scan(by_user, folded)


# ------------------------------------------------------------------------------------------ 6. write footprint
async def write_footprint(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    tables = await ctx.db.fetch(
        "SELECT fqn, sum(writes) AS writes, sum(written_bytes) AS written_bytes, sum(written_rows) AS written_rows, "
        "count(DISTINCT user_name) AS writers FROM platform_metrics_tables WHERE hour >= %s AND writes > 0 "
        "GROUP BY 1 ORDER BY 3 DESC, 2 DESC LIMIT 20", since)
    users = await ctx.db.fetch(
        "SELECT user_name, sum(writes) AS writes, sum(written_bytes) AS written_bytes, sum(written_rows) AS written_rows "
        "FROM platform_metrics_tables WHERE hour >= %s AND writes > 0 GROUP BY 1", since)
    tm = await team_map(ctx, [u["user_name"] for u in users])
    teams = reduce_by(users, lambda r: tm.get(r["user_name"], "Unassigned"), ("writes", "written_bytes", "written_rows"))
    return {"by_table": [{k: (int(v) if k != "fqn" else v) for k, v in t.items()} for t in tables],
            "by_team": sorted(({"team": t["key"], "writes": int(t["writes"]), "written_bytes": int(t["written_bytes"]),
                                "written_rows": int(t["written_rows"])} for t in teams), key=lambda x: -x["written_bytes"]),
            "total_written_bytes": int(sum(u["written_bytes"] for u in users))}


# ------------------------------------------------------------------------------------------ 7. table heat
def shape_heat(overview: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    dead = sorted((r for r in rows if r["rating"] == "dormant"), key=lambda r: -(r["storage_bytes"] or 0))[:TOP]
    return {"available": True, "total": overview["total"], "counts": overview["counts"], "bytes": overview["bytes"],
            "history_days": overview["history_days"], "top_hot": overview["top_hot"][:10],
            "dead": [{k: r.get(k) for k in ("fqn", "storage_bytes", "idle_days", "owner", "team", "kind")} for r in dead],
            "dead_bytes": int(overview["bytes"].get("dormant", 0)), "link": "/observability/heat"}


async def table_heat(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    if ctx.registry.service("dataset_heat") is None:
        return {"available": False, "reason": "the dataset_heat feature is not installed"}
    from console_api.features.dataset_heat import config as heat_cfg
    from console_api.features.dataset_heat import service as heat

    cfg = await heat_cfg.load(ctx.db)
    rows, meta = await heat.build_rows(ctx, cfg)
    return shape_heat(heat.overview(rows, meta), rows)


# ------------------------------------------------------------------------------------------ 8. view usage
def shape_views(views: list[dict[str, Any]], bases: list[dict[str, Any]], n_views: int) -> dict[str, Any]:
    unused = sum(1 for v in views if not v["reads"])
    return {"views": [{"view": v["view"], "reads": int(v["reads"]), "users": int(v["users"]), "base_tables": sorted(v["base_tables"])[:8],
                       "base_count": len(v["base_tables"])} for v in views],
            "base_tables": [{"table": b["table"], "reads_via_views": int(b["reads"]), "views": int(b["views"])} for b in bases],
            "total_views": n_views, "unread_views_in_top": unused}


async def view_usage(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    q_views = (
        "SELECT e.dst AS view, array_agg(DISTINCT e.src) AS base_tables, COALESCE(sum(t.reads), 0) AS reads, count(DISTINCT t.user_name) AS users "
        "FROM lineage_edges e LEFT JOIN platform_metrics_tables t ON t.fqn = e.dst AND t.hour >= %s "
        "WHERE e.edge_type = 'view' AND NOT e.stale GROUP BY e.dst ORDER BY reads DESC, e.dst LIMIT 25")
    q_bases = (
        "SELECT e.src AS \"table\", count(DISTINCT e.dst) AS views, COALESCE(sum(t.reads), 0) AS reads "
        "FROM lineage_edges e LEFT JOIN platform_metrics_tables t ON t.fqn = e.dst AND t.hour >= %s "
        "WHERE e.edge_type = 'view' AND NOT e.stale GROUP BY e.src ORDER BY reads DESC, e.src LIMIT 15")
    views = await optional(ctx.db.fetch(q_views, since))
    if views is None:
        return {"available": False, "reason": "the lineage feature is not installed"}
    bases = await ctx.db.fetch(q_bases, since)
    n = await ctx.db.fetchval("SELECT count(DISTINCT dst) FROM lineage_edges WHERE edge_type = 'view' AND NOT stale")
    return {"available": True, **shape_views(views, bases, int(n or 0))}


# ------------------------------------------------------------------------------------------ 9. repeated queries
def recommend(runs: int, avg_cpu_s: float, avg_scan_bytes: float, n_users: int) -> str:
    """materialized view: heavy and repeated; result cache: cheap but very repeated; watch: otherwise."""
    if runs >= 20 and (avg_cpu_s >= 5 or avg_scan_bytes >= 64 * MB):
        return "materialized view"
    if runs >= 10 and (n_users >= 2 or runs >= 50):
        return "result cache"
    return "watch"


def shape_repeats(rows: list[dict[str, Any]], extra: dict[str, dict[str, set[str]]]) -> dict[str, Any]:
    out = []
    for r in rows:
        runs = int(r["runs"])
        avg_cpu, avg_scan = r["cpu_s"] / runs, r["scan_bytes"] / runs
        e = extra.get(r["fingerprint"], {})
        out.append({"fingerprint": r["fingerprint"], "runs": runs, "cpu_s": num(r["cpu_s"], 1), "avg_cpu_s": num(avg_cpu, 3),
                    "avg_scan_bytes": int(avg_scan), "saved_cpu_s": num(r["cpu_s"] * (runs - 1) / runs, 1),
                    "users": sorted(e.get("users", ()))[:6], "n_users": len(e.get("users", ())), "tools": sorted(e.get("tools", ()))[:4],
                    "tables": sorted(e.get("tables", ()))[:4], "sample_sql": r["sample_sql"],
                    "recommendation": recommend(runs, avg_cpu, avg_scan, len(e.get("users", ())))})
    return {"rows": out, "min_runs": 5}


async def repeated_queries(ctx: Any, since: Any, bucket: str, min_runs: int = 5, **_: Any) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT fingerprint, sum(runs) AS runs, sum(cpu_s) AS cpu_s, sum(wall_s) AS wall_s, sum(scan_bytes) AS scan_bytes, "
        "(array_agg(sample_sql ORDER BY day DESC))[1] AS sample_sql FROM platform_metrics_fingerprints WHERE day >= %s "
        "GROUP BY fingerprint HAVING sum(runs) >= %s ORDER BY sum(cpu_s) * (sum(runs) - 1) / sum(runs) DESC, sum(runs) DESC LIMIT 20",
        since.date(), min_runs)
    extra: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    if rows:
        for d in await ctx.db.fetch("SELECT fingerprint, users, tools, tables FROM platform_metrics_fingerprints "
                                    "WHERE day >= %s AND fingerprint = ANY(%s)", since.date(), [r["fingerprint"] for r in rows]):
            for k in ("users", "tools", "tables"):
                extra[d["fingerprint"]][k].update(d[k] or [])
    return {**shape_repeats(rows, extra), "min_runs": min_runs}


# ------------------------------------------------------------------------------------------ 10. client adoption
def shape_adoption(tools: list[dict[str, Any]], drivers: list[dict[str, Any]], trend: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    fam = reduce_by(tools, lambda r: tool_family(r["tool"]), ("queries",))
    total = sum(f["queries"] for f in fam) or 1
    users_by: dict[str, set[str]] = defaultdict(set)
    for r in tools:
        users_by[tool_family(r["tool"])].add(r["user_name"])
    tool_rows = sorted(({"tool": f["key"], "queries": int(f["queries"]), "users": len(users_by[f["key"]]),
                         "share": num(f["queries"] / total, 4)} for f in fam), key=lambda x: -x["queries"])
    drv: dict[tuple[str, str], dict[str, Any]] = {}
    for r in drivers:
        d = drv.setdefault((r["driver"], major(r["driver_version"])), {"driver": r["driver"], "version": major(r["driver_version"]), "queries": 0, "_u": set()})
        d["queries"] += int(r["queries"])
        d["_u"].add(r["user_name"])
    driver_rows = sorted(({"driver": d["driver"], "version": d["version"], "queries": d["queries"], "users": len(d["_u"])} for d in drv.values()),
                         key=lambda x: -x["queries"])[:20]
    top = [t["tool"] for t in tool_rows[:6]]
    by_t: dict[str, dict[str, Any]] = {}
    for r in trend:
        f = tool_family(r["tool"])
        if f in top:
            row = by_t.setdefault(label(r["t"], bucket), {"t": label(r["t"], bucket)})
            row[f] = row.get(f, 0) + int(r["queries"])
    return {"tools": tool_rows, "drivers": driver_rows, "trend": [by_t[k] for k in sorted(by_t)], "trend_tools": top}


async def client_adoption(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    tools = await ctx.db.fetch("SELECT tool, user_name, sum(queries) AS queries FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1, 2", since)
    drivers = await ctx.db.fetch("SELECT driver, driver_version, user_name, sum(queries) AS queries FROM platform_metrics_hourly "
                                 "WHERE hour >= %s GROUP BY 1, 2, 3", since)
    trend = await ctx.db.fetch(f"SELECT date_trunc('{'day' if bucket == 'hour' else bucket}', {H}) AS t, tool, sum(queries) AS queries "
                               "FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1, 2 ORDER BY 1", since)
    return shape_adoption(tools, drivers, trend, "day")


# ------------------------------------------------------------------------------------------ 11. memory pressure
def shape_memory(days: list[dict[str, Any]], top: list[dict[str, Any]], heap_bytes: int | None, bucket: str) -> dict[str, Any]:
    series = [{"t": label(d["t"], bucket), "peak_mem_bytes": int(d["peak"]), "spill_events": int(d["spills"]), "spilled_bytes": int(d["spilled"]),
               "pct_of_heap": ratio(d["peak"], heap_bytes) if heap_bytes else None} for d in days]
    return {"series": series, "heap_bytes": heap_bytes, "spill_events": sum(s["spill_events"] for s in series),
            "spilled_bytes": sum(s["spilled_bytes"] for s in series), "peak_mem_bytes": max((s["peak_mem_bytes"] for s in series), default=0),
            "top": [{"query_id": t["query_id"], "ts": iso(t["ts"]), "user": t["user_name"], "tool": t["tool"], "peak_mem": int(t["peak_mem"]),
                     "spilled_bytes": int(t["spilled_bytes"]), "wall_s": num(t["wall_s"], 2), "sql": t["sample_sql"],
                     "pct_of_heap": ratio(t["peak_mem"], heap_bytes) if heap_bytes else None} for t in top]}


async def memory_pressure(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    days = await ctx.db.fetch(
        f"SELECT date_trunc('{bucket}', {H}) AS t, max(peak_mem_max) AS peak, sum(spill_events) AS spills, sum(spilled_bytes) AS spilled "
        "FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 ORDER BY 1", since)
    top = await ctx.db.fetch("SELECT * FROM platform_metrics_memory WHERE ts >= %s ORDER BY peak_mem DESC, spilled_bytes DESC LIMIT 10", since)
    heap = await ctx.db.fetchval("SELECT heap_max FROM platform_metrics_capacity WHERE heap_max > 0 ORDER BY simulated, hour DESC LIMIT 1")
    return shape_memory(days, top, int(heap) if heap else None, bucket)


METRIC_FUNCS = {
    "failure_rate": failure_rate, "queue_wait": queue_wait, "plan_vs_exec": plan_vs_exec, "cost_by_dim": cost_by_dim,
    "scan_efficiency": scan_efficiency, "write_footprint": write_footprint, "table_heat": table_heat, "view_usage": view_usage,
    "repeated_queries": repeated_queries, "client_adoption": client_adoption, "memory_pressure": memory_pressure,
}


async def build(ctx: Any, funcs: dict[str, Any], tab: str, days: float, **kw: Any) -> dict[str, Any]:
    """Run every metric of a tab; a failing metric reports its error and does not take the page down."""
    d = clamp_days(days)
    since, bucket = since_of(d), bucket_of(d)
    out: dict[str, Any] = {}
    for mid in catalog.for_tab(tab):
        try:
            out[mid] = {**catalog.info(mid), **(await funcs[mid](ctx, since, bucket, **kw))}
        except Exception as e:
            ctx.log.warning("platform_metrics %s failed", mid, exc_info=True)
            out[mid] = {**catalog.info(mid), "error": str(e)[:300]}
    return {"tab": tab, "window": {"days": d, "since": iso(since), "bucket": bucket}, "metrics": out}


async def query_plane(ctx: Any, days: float = 7, dim: str = "user") -> dict[str, Any]:
    return await build(ctx, METRIC_FUNCS, "query", days, dim=dim)
