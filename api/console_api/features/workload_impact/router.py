"""/api/v1/workload_impact: status board per app, app detail, open workload_impact incidents."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx

router = APIRouter(tags=["workload_impact"])

KEY_PREFIX = "wi:"


def board_status(failures: int, open_incidents: int) -> str:
    """red: an open workload_impact incident; amber: failures in the last hour; green otherwise."""
    if open_incidents > 0:
        return "red"
    if failures > 0:
        return "amber"
    return "green"


async def _open_incidents(ctx: Ctx) -> list[dict[str, Any]]:
    return await ctx.db.fetch(
        "SELECT id, severity, title, detail, dedup_key, status, opened_at, last_seen_at, count "
        "FROM incidents_open WHERE kind = 'workload_impact' ORDER BY last_seen_at DESC"
    )


def _incident_app(row: dict[str, Any]) -> str | None:
    d = row.get("detail")
    if isinstance(d, dict) and d.get("app_name"):
        return str(d["app_name"])
    key = str(row.get("dedup_key") or "")
    if key.startswith(KEY_PREFIX):
        return key[len(KEY_PREFIX):].rsplit(":", 1)[0]
    return None


@router.get("/status-board")
async def status_board(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    stats = await ctx.db.fetch(
        "SELECT v.app_name AS app_name, "
        "CASE WHEN bool_or(v.workload_type = 'prod_app') THEN 'prod_app' ELSE 'dashboard' END AS workload_type, "
        "count(*)::int AS queries, count(*) FILTER (WHERE e.state = 'FAILED')::int AS failures, "
        "max(e.end_time) AS last_query_at "
        "FROM query_events_completed e JOIN workload_classifier_v v ON v.query_id = e.query_id "
        "WHERE NOT e.internal AND v.workload_type IN ('dashboard', 'prod_app') "
        "AND e.end_time > now() - interval '1 hour' GROUP BY v.app_name"
    )
    by_app: dict[str, dict[str, Any]] = {}
    for r in stats:
        app = r["app_name"] or "unknown"
        by_app[app] = {
            "app_name": app, "workload_type": r["workload_type"], "queries": int(r["queries"]),
            "failures": int(r["failures"]), "last_query_at": r.get("last_query_at"), "incidents": [],
        }
    for inc in await _open_incidents(ctx):
        app = _incident_app(inc)
        if app is None:
            continue
        d = inc.get("detail") if isinstance(inc.get("detail"), dict) else {}
        a = by_app.setdefault(
            app,
            {"app_name": app, "workload_type": d.get("workload_type", "dashboard"), "queries": 0, "failures": 0,
             "last_query_at": None, "incidents": []},
        )
        a["incidents"].append({"id": inc["id"], "title": inc["title"], "severity": inc["severity"],
                               "count": inc["count"]})
    items = []
    for a in by_app.values():
        a["status"] = board_status(a["failures"], len(a["incidents"]))
        items.append(a)
    order = {"red": 0, "amber": 1, "green": 2}
    items.sort(key=lambda a: (order[a["status"]], a["app_name"]))
    return {"items": items, "total": len(items)}


@router.get("/incidents")
async def incidents(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await _open_incidents(ctx)
    return {"items": rows, "total": len(rows)}


@router.get("/apps/{app}")
async def app_detail(app: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    windows = await ctx.db.fetch(
        "SELECT app_name, error_code, window_start, failures, users, tables, workload_type, sample_query_id "
        "FROM workload_impact_windows WHERE app_name = %s AND window_start > now() - interval '24 hours' "
        "ORDER BY window_start DESC, error_code",
        app,
    )
    incs = [i for i in await _open_incidents(ctx) if _incident_app(i) == app]
    if not windows and not incs:
        raise HTTPException(status_code=404, detail=f"no workload impact data for app {app!r}")
    hour = await ctx.db.fetchrow(
        "SELECT count(*)::int AS queries, count(*) FILTER (WHERE e.state = 'FAILED')::int AS failures "
        "FROM query_events_completed e JOIN workload_classifier_v v ON v.query_id = e.query_id "
        "WHERE NOT e.internal AND v.app_name = %s AND v.workload_type IN ('dashboard', 'prod_app') "
        "AND e.end_time > now() - interval '1 hour'",
        app,
    ) or {}
    failures = int(hour.get("failures") or 0)
    return {
        "app_name": app,
        "status": board_status(failures, len(incs)),
        "queries_last_hour": int(hour.get("queries") or 0),
        "failures_last_hour": failures,
        "incidents": incs,
        "windows": windows,
    }
