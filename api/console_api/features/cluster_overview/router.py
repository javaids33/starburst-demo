"""HTTP API for cluster_overview, mounted at /api/v1/cluster_overview.

GET  /summary                  version, uptime, nodes, live counts, heap
GET  /history?minutes=60       sampled history (7 day retention)
GET  /queries/live             RUNNING|QUEUED|PLANNING|STARTING|FINISHING queries
POST /queries/{id}/kill        admin only; CALL system.runtime.kill_query
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin
from console_api.core.sqlsafe import sql_literal
from console_api.core.tags import console_tags

from .service import (
    BLOCKED_STATES,
    MAX_HISTORY_MINUTES,
    NODES_SQL,
    QUEUED_STATES,
    RUNNING_STATES,
    SAMPLE_COLUMNS,
    TrinoUnavailable,
    live_queries_sql,
    parse_trino_duration,
    state_counts_sql,
    trino_rest,
    trino_rows,
    valid_query_id,
)

router = APIRouter()

SOURCE = "console-cluster_overview"
LIVE_COLUMNS = (
    "query_id",
    "state",
    "user",
    "source",
    "query",
    "resource_group_id",
    "queued_time_ms",
    "analysis_time_ms",
    "planning_time_ms",
    "created",
    "started",
)
NODE_COLUMNS = ("node_id", "http_uri", "node_version", "coordinator", "state")


def _tags(kind: str) -> list[str]:
    return console_tags("cluster_overview", kind=kind)


def _unavailable(e: Exception) -> HTTPException:
    return HTTPException(503, f"trino unavailable: {e}")


def _trino(ctx: Ctx) -> Any:
    if ctx.trino is None:
        raise HTTPException(503, "trino client is not available")
    return ctx.trino


@router.get("/summary")
async def summary(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    trino = _trino(ctx)
    try:
        info = await trino_rest(trino, "/v1/info")
        status = await trino_rest(trino, "/v1/status")
        counts = await trino_rows(
            trino, state_counts_sql(), source=SOURCE, user=str(user), client_tags=_tags("summary")
        )
        node_rows = await trino_rows(trino, NODES_SQL, source=SOURCE, user=str(user), client_tags=_tags("summary"))
    except TrinoUnavailable as e:
        raise _unavailable(e) from e
    by_state = {str(s): int(n) for s, n in counts}
    nodes = [dict(zip(NODE_COLUMNS, r, strict=False)) for r in node_rows]
    info = info or {}
    status = status or {}
    return {
        "version": (info.get("nodeVersion") or {}).get("version"),
        "uptime": parse_trino_duration(info.get("uptime")),
        "uptime_text": info.get("uptime"),
        "environment": info.get("environment"),
        "coordinator": bool(info.get("coordinator")),
        "starting": bool(info.get("starting")),
        "active_nodes": sum(1 for n in nodes if n.get("state") == "active"),
        "running": sum(by_state.get(s, 0) for s in RUNNING_STATES),
        "queued": sum(by_state.get(s, 0) for s in QUEUED_STATES),
        "blocked": sum(by_state.get(s, 0) for s in BLOCKED_STATES),
        "heap_used_bytes": status.get("heapUsed"),
        "heap_max_bytes": status.get("heapAvailable"),
        "cpu_load": status.get("processCpuLoad"),
        "processors": status.get("processors"),
        "nodes": nodes,
    }


@router.get("/history")
async def history(
    minutes: int = Query(default=60, ge=1, le=MAX_HISTORY_MINUTES),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    cols = ", ".join(SAMPLE_COLUMNS)
    rows = await ctx.db.fetch(
        f"SELECT {cols} FROM cluster_overview_samples WHERE ts >= now() - make_interval(mins => %s) ORDER BY ts",
        minutes,
    )
    return {"items": rows, "total": len(rows), "minutes": minutes}


@router.get("/queries/live")
async def live_queries(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    trino = _trino(ctx)
    try:
        rows = await trino_rows(trino, live_queries_sql(), source=SOURCE, user=str(user), client_tags=_tags("live"))
    except TrinoUnavailable as e:
        raise _unavailable(e) from e
    items = [dict(zip(LIVE_COLUMNS, r, strict=False)) for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/queries/{query_id}/kill", dependencies=[Depends(require_admin)])
async def kill_query(query_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    if not valid_query_id(query_id):
        raise HTTPException(400, "invalid query id")
    trino = _trino(ctx)
    sql = f"CALL system.runtime.kill_query(query_id => {sql_literal(query_id)}, message => 'killed from Trino Console')"
    try:
        res = await trino.execute(sql, user=str(user), source=SOURCE, client_tags=_tags("kill"))
    except Exception as e:
        raise _unavailable(e) from e
    if res.error is not None:
        msg = res.error.message or ""
        if "not found" in msg.lower():
            raise HTTPException(404, f"query {query_id} not found")
        raise HTTPException(502, f"kill failed: {msg}")
    ctx.log.info("query %s killed by %s", query_id, user)
    return {"query_id": query_id, "killed": True}
