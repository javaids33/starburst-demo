# ruff: noqa: E501
"""Governance and platform metrics: access denials, grant churn, worksheets, job reliability, platform jobs."""

from __future__ import annotations

from typing import Any

from . import qplane, testdata
from .common import H, iso, label, num, optional, ratio, reduce_by, team_map

# ------------------------------------------------------------------------------------------ access denied
API_KEY = {403: "api_403", 401: "api_401", 422: "api_422"}  # 422 = refused by the workflow_rbac write guard


def shape_denied(q: list[dict[str, Any]], api: list[dict[str, Any]], users: list[dict[str, Any]], tables: list[dict[str, Any]], bucket: str,
                 api_users: list[dict[str, Any]] | None = None, endpoints: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    blank = {"queries": 0, "denied_queries": 0, "api_403": 0, "api_401": 0, "api_422": 0}
    by: dict[str, dict[str, Any]] = {}
    for r in q:
        t = label(r["t"], bucket)
        by.setdefault(t, {"t": t, **blank})
        by[t]["queries"] += int(r["queries"])
        by[t]["denied_queries"] += int(r["denied"])
    for r in api:
        t = label(r["t"], bucket)
        by.setdefault(t, {"t": t, **blank})
        by[t][API_KEY.get(int(r["status"]), "api_401")] += int(r["n"])
    series = [{**v, "api_denied": v["api_403"] + v["api_401"] + v["api_422"], "rate": ratio(v["denied_queries"], v["queries"]) or 0.0}
              for _, v in sorted(by.items())]
    tq = sum(s["queries"] for s in series)
    td = sum(s["denied_queries"] for s in series)
    ta = sum(s["api_denied"] for s in series)
    per_user: dict[str, dict[str, Any]] = {}
    for u in users:
        per_user.setdefault(u["user_name"], {"user": u["user_name"], "denied_queries": 0, "api_denied": 0})["denied_queries"] += int(u["denied"])
    for u in api_users or []:
        per_user.setdefault(u["user_name"], {"user": u["user_name"], "denied_queries": 0, "api_denied": 0})["api_denied"] += int(u["n"])
    top = sorted(({**v, "denied": v["denied_queries"] + v["api_denied"]} for v in per_user.values()), key=lambda v: (-v["denied"], v["user"]))
    return {"series": series, "totals": {"queries": tq, "denied_queries": td, "rate": ratio(td, tq) or 0.0,
                                         "api_403": sum(s["api_403"] for s in series), "api_401": sum(s["api_401"] for s in series),
                                         "api_422": sum(s["api_422"] for s in series), "api_denied": ta, "denied_total": td + ta,
                                         "denied_users": len(per_user),
                                         # denied actions as a share of all gated actions seen: queries plus denied API calls
                                         "combined_rate": ratio(td + ta, tq + ta) or 0.0},
            "top_users": top[:10],
            "top_tables": [{"table": t["tbl"], "denied": int(t["n"])} for t in tables],
            "top_endpoints": [{"endpoint": e["endpoint"], "denied": int(e["n"])} for e in endpoints or []],
            "api_note": "API denials (401, 403 and 422 from the write guard) come from the console's access-event record; "
                        "test users are excluded"}


async def access_denied(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    nt = testdata.USER_RE
    q = await ctx.db.fetch(f"SELECT date_trunc('{bucket}', {H}) AS t, sum(queries) AS queries, sum(denied) AS denied "
                           "FROM platform_metrics_hourly WHERE hour >= %s GROUP BY 1 ORDER BY 1", since)
    api = await ctx.db.fetch(f"SELECT date_trunc('{bucket}', {H}) AS t, status, sum(n) AS n FROM platform_metrics_api WHERE hour >= %s AND user_name !~* %s GROUP BY 1, 2", since, nt)
    users = await ctx.db.fetch("SELECT user_name, sum(denied) AS denied FROM platform_metrics_hourly WHERE hour >= %s AND denied > 0 "
                               "GROUP BY 1 ORDER BY 2 DESC LIMIT 10", since)
    api_users = await ctx.db.fetch("SELECT user_name, sum(n) AS n FROM platform_metrics_api WHERE hour >= %s AND user_name !~* %s GROUP BY 1 ORDER BY 2 DESC LIMIT 20", since, nt)
    tables = await ctx.db.fetch("SELECT t AS tbl, count(*) AS n FROM platform_metrics_denials d, unnest(d.tables) t WHERE d.ts >= %s "
                                "GROUP BY 1 ORDER BY 2 DESC LIMIT 10", since)
    endpoints = await optional(ctx.db.fetch("SELECT method || ' ' || split_part(path, '?', 1) AS endpoint, count(*) AS n FROM core_access_events "
                                            "WHERE denied AND ts >= %s AND user_name !~* %s GROUP BY 1 ORDER BY 2 DESC LIMIT 10", since, nt), [])
    return shape_denied(q, api, users, tables, bucket, api_users, endpoints)


# ------------------------------------------------------------------------------------------ grant churn
def shape_churn(counts: list[dict[str, Any]], recent: list[dict[str, Any]], current: dict[str, int], bucket: str) -> dict[str, Any]:
    by: dict[str, dict[str, Any]] = {}
    for r in counts:
        t = label(r["t"], bucket)
        by.setdefault(t, {"t": t, "grant": 0, "member": 0, "mapping": 0, "simulated": False})
        by[t][r["kind"]] += int(r["n"])
        by[t]["simulated"] = by[t]["simulated"] or bool(r["simulated"])
    sim = any(r["simulated"] for r in recent) or any(v["simulated"] for v in by.values())
    return {"series": [by[k] for k in sorted(by)], "current": current, "total_changes": sum(v["grant"] + v["member"] + v["mapping"] for v in by.values()),
            "recent": [{"ts": iso(r["ts"]), "kind": r["kind"], "action": r["action"], "subject": r["subject"], "detail": r["detail"],
                        "simulated": bool(r["simulated"])} for r in recent],
            "seeded": sim, "note": "includes seeded history (simulated, not live)" if sim else None}


async def grant_churn(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    counts = await ctx.db.fetch(f"SELECT date_trunc('{bucket}', (ts AT TIME ZONE 'UTC')) AS t, kind, bool_or(simulated) AS simulated, count(*) AS n "
                                "FROM platform_metrics_audit WHERE ts >= %s GROUP BY 1, 2 ORDER BY 1", since)
    recent = await ctx.db.fetch("SELECT ts, kind, action, subject, detail, simulated FROM platform_metrics_audit WHERE ts >= %s ORDER BY ts DESC LIMIT 25", since)
    current = {}
    for kind, tbl in (("grants", "workflow_rbac_grants"), ("members", "teams_members"), ("mappings", "teams_mappings")):
        current[kind] = int(await optional(ctx.db.fetchval(f"SELECT count(*) FROM {tbl}"), 0) or 0)
    return shape_churn(counts, recent, current, bucket)


# ------------------------------------------------------------------------------------------ worksheets
def shape_worksheets(saved: list[dict[str, Any]], runs: list[dict[str, Any]], team_of: dict[str, str], series: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    owners: dict[str, dict[str, Any]] = {}
    for s in saved:
        owners[s["owner"]] = {"user": s["owner"], "saved": int(s["saved"]), "shared": int(s["shared"]), "editor_runs": 0}
    for r in runs:
        o = owners.setdefault(r["user_name"], {"user": r["user_name"], "saved": 0, "shared": 0, "editor_runs": 0})
        o["editor_runs"] += int(r["runs"])
    rows = sorted(owners.values(), key=lambda o: -(o["editor_runs"] + o["saved"]))
    teams = reduce_by([{**o, "user_name": o["user"]} for o in rows], lambda r: team_of.get(r["user_name"], "Unassigned"), ("saved", "shared", "editor_runs"))
    return {"by_user": rows[:20], "by_team": sorted(({"team": t["key"], "users": t["members"], "saved": t["saved"], "shared": t["shared"],
                                                        "editor_runs": t["editor_runs"]} for t in teams), key=lambda x: -x["editor_runs"]),
            "series": [{"t": label(s["t"], bucket), "runs": int(s["runs"])} for s in series],
            "totals": {"saved": sum(o["saved"] for o in rows), "shared": sum(o["shared"] for o in rows), "editor_runs": sum(o["editor_runs"] for o in rows)}}


async def worksheet_usage(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    saved = await optional(ctx.db.fetch("SELECT owner, count(*) AS saved, count(*) FILTER (WHERE shared) AS shared FROM query_editor_saved WHERE owner !~* %s GROUP BY 1", testdata.USER_RE), [])
    runs = await ctx.db.fetch("SELECT user_name, sum(queries) AS runs FROM platform_metrics_hourly WHERE hour >= %s AND tool = 'console/editor' GROUP BY 1", since)
    series = await ctx.db.fetch(f"SELECT date_trunc('{bucket}', {H}) AS t, sum(queries) AS runs FROM platform_metrics_hourly "
                                "WHERE hour >= %s AND tool = 'console/editor' GROUP BY 1 ORDER BY 1", since)
    users = sorted({s["owner"] for s in saved} | {r["user_name"] for r in runs})
    return shape_worksheets(saved, runs, await team_map(ctx, users), series, bucket)


# ------------------------------------------------------------------------------------------ job reliability
# jobs and DAGs created by tests (name, team or owner with a test prefix) are left out of every reliability number
TEST_OWNERS = "SELECT id FROM {t} WHERE name ~* %s OR COALESCE(team, '') ~* %s OR COALESCE(owner, '') ~* %s"
TEST_ARGS = (testdata.SEG_RE, testdata.TEAM_RE, testdata.USER_RE)


def shape_jobs(jobs_day: list[dict[str, Any]], dags_day: list[dict[str, Any]], recovery: dict[str, Any], worst: list[dict[str, Any]], bucket: str) -> dict[str, Any]:
    def fold(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        s = [{"t": label(r["t"], bucket), "runs": int(r["runs"]), "succeeded": int(r["ok"]), "failed": int(r["runs"]) - int(r["ok"]),
              "success_rate": ratio(r["ok"], r["runs"]), "retries": int(r.get("retries") or 0)} for r in rows]
        runs, ok = sum(x["runs"] for x in s), sum(x["succeeded"] for x in s)
        return s, {"runs": runs, "succeeded": ok, "success_rate": ratio(ok, runs), "retries": sum(x["retries"] for x in s)}
    js, jt = fold(jobs_day)
    ds, dt = fold(dags_day)
    return {"jobs": {"series": js, "totals": jt}, "dags": {"series": ds, "totals": dt},
            "recovery": {"failures": int(recovery.get("failures") or 0), "recovered": int(recovery.get("recovered") or 0),
                         "mttr_s": None if recovery.get("mttr_s") is None else num(recovery["mttr_s"], 1)},
            "least_reliable": [{"job": w["name"], "team": w["team"], "runs": int(w["runs"]), "failed": int(w["failed"]),
                                "failure_rate": ratio(w["failed"], w["runs"])} for w in worst]}


async def job_reliability(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    def day_sql(table: str, owner_fk: str, owners: str, retries: str) -> str:
        return (f"SELECT date_trunc('{bucket}', (finished_at AT TIME ZONE 'UTC')) AS t, count(*) AS runs, count(*) FILTER (WHERE state = 'succeeded') AS ok, "
                f"{retries} AS retries FROM {table} WHERE finished_at >= %s AND {owner_fk} NOT IN ({TEST_OWNERS.format(t=owners)}) GROUP BY 1 ORDER BY 1")
    jobs = await optional(ctx.db.fetch(day_sql("jobs_runs", "job_id", "jobs_jobs", "COALESCE(sum(GREATEST(attempt - 1, 0)), 0)"), since, *TEST_ARGS), [])
    dags = await optional(ctx.db.fetch(day_sql("dags_runs", "dag_id", "dags_dags", "0"), since, *TEST_ARGS), [])
    rec = await optional(ctx.db.fetchrow(
        "SELECT count(*) AS failures, count(nxt) AS recovered, avg(EXTRACT(EPOCH FROM (nxt - finished_at))) AS mttr_s FROM ("
        " SELECT r.finished_at, (SELECT min(r2.finished_at) FROM jobs_runs r2 WHERE r2.job_id = r.job_id AND r2.state = 'succeeded' "
        "  AND r2.finished_at > r.finished_at) AS nxt FROM jobs_runs r WHERE r.state = 'failed' AND r.finished_at >= %s "
        f" AND r.job_id NOT IN ({TEST_OWNERS.format(t='jobs_jobs')})) f", since, *TEST_ARGS), {}) or {}
    worst = await optional(ctx.db.fetch(
        "SELECT j.name, j.team, count(*) AS runs, count(*) FILTER (WHERE r.state = 'failed') AS failed FROM jobs_runs r JOIN jobs_jobs j ON j.id = r.job_id "
        "WHERE r.finished_at >= %s AND j.name !~* %s AND COALESCE(j.team, '') !~* %s AND COALESCE(j.owner, '') !~* %s "
        "GROUP BY 1, 2 HAVING count(*) FILTER (WHERE r.state = 'failed') > 0 ORDER BY 4 DESC, 3 DESC LIMIT 8", since, testdata.SEG_RE, testdata.TEAM_RE, testdata.USER_RE), [])
    return shape_jobs(jobs, dags, rec, worst, bucket)


# ------------------------------------------------------------------------------------------ platform jobs
def shape_platform_jobs(internal: list[dict[str, Any]], maint: list[dict[str, Any]], inventory: dict[str, Any], retention: dict[str, Any], bucket: str) -> dict[str, Any]:
    by_src: dict[str, dict[str, Any]] = {}
    by_t: dict[str, dict[str, Any]] = {}
    for r in internal:
        s = by_src.setdefault(r["source"], {"source": r["source"], "queries": 0, "failed": 0, "wall_s": 0.0})
        s["queries"] += int(r["queries"])
        s["failed"] += int(r["failed"])
        s["wall_s"] += float(r["wall_s"])
        t = label(r["t"], bucket)
        by_t.setdefault(t, {"t": t, "queries": 0})["queries"] += int(r["queries"])
    top = sorted(by_src.values(), key=lambda s: -s["queries"])
    return {"internal_total": sum(s["queries"] for s in top), "by_source": [{**s, "wall_s": num(s["wall_s"], 1)} for s in top[:12]],
            "series": [by_t[k] for k in sorted(by_t)],
            "iceberg_maintenance": [{"action": m["action"], "runs": int(m["runs"]), "last": iso(m["last"])} for m in maint],
            "inventory": {"objects": int(inventory.get("objects") or 0), "last_crawl": iso(inventory.get("last_seen")), "tables": int(inventory.get("tables") or 0),
                          "columns": int(inventory.get("columns") or 0)},
            "retention": {"days": retention.get("days"), "oldest_event": iso(retention.get("oldest")), "events": int(retention.get("events") or 0),
                          "rollup_outlives_retention": True}}


async def platform_jobs(ctx: Any, since: Any, bucket: str, **_: Any) -> dict[str, Any]:
    internal = await ctx.db.fetch(f"SELECT date_trunc('{bucket}', {H}) AS t, source, sum(queries) AS queries, sum(failed) AS failed, sum(wall_s) AS wall_s "
                                  "FROM platform_metrics_internal WHERE hour >= %s GROUP BY 1, 2", since)
    maint = await optional(ctx.db.fetch("SELECT action, count(*) AS runs, max(ts) AS last FROM iceberg_maintenance_results WHERE ts >= %s GROUP BY 1 ORDER BY 2 DESC", since), [])
    inv = await optional(ctx.db.fetchrow("SELECT count(*) FILTER (WHERE NOT dropped) AS objects, count(*) FILTER (WHERE level = 'table' AND NOT dropped) AS tables, "
                                         "count(*) FILTER (WHERE level = 'column' AND NOT dropped) AS columns, max(last_seen_at) AS last_seen FROM gov_inventory_objects"), {}) or {}
    ret = await ctx.db.fetchrow("SELECT min(end_time) AS oldest, count(*) AS events FROM query_events") or {}
    return shape_platform_jobs(internal, maint, inv, {**ret, "days": int(getattr(ctx.settings, "event_retention_days", 30))}, bucket)


METRIC_FUNCS = {"access_denied": access_denied, "grant_churn": grant_churn, "worksheet_usage": worksheet_usage,
                "job_reliability": job_reliability, "platform_jobs": platform_jobs}


async def governance(ctx: Any, days: float = 30) -> dict[str, Any]:
    return await qplane.build(ctx, METRIC_FUNCS, "governance", days)


