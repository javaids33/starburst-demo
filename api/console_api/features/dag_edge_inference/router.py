"""/api/v1/dag_edge_inference: suggested DAG edges from observed job reads and writes."""

from __future__ import annotations

import inspect
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx
from .engine import suggest

router = APIRouter()


def _dags_service() -> Any:
    """The dags feature's service module (get_dag / get_version / update_dag). Resolved lazily."""
    try:
        from ..dags import service as dags_service
    except ImportError as e:  # pragma: no cover - dags is a hard requirement of this feature
        raise HTTPException(503, "the dags feature is not available") from e
    return dags_service


def _map_dag_error(e: Exception) -> None:
    from ..dags.graph import DagError
    from ..dags.service import Conflict, NotFound

    if isinstance(e, DagError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, NotFound):
        raise HTTPException(404, f"not found: {e.args[0] if e.args else ''}") from e
    raise e


async def _authz(ctx: Ctx, user: str, action: str, team: str | None) -> None:
    fn = ctx.registry.get("authz", "workflow_rbac")
    if fn is None:
        return
    ok = fn(user, action, {"type": "dag", "team": team})
    if inspect.isawaitable(ok):
        ok = await ok
    if not ok:
        raise HTTPException(403, f"not allowed to {action} DAGs of team {team!r}")


async def _load_dag(ctx: Ctx, dag_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        uuid.UUID(str(dag_id))
    except ValueError as e:
        raise HTTPException(404, f"not found: {dag_id}") from e
    svc = _dags_service()
    dag = await svc.get_dag(ctx.db, dag_id)
    if dag is None:
        raise HTTPException(404, f"not found: {dag_id}")
    ver = await svc.get_version(ctx.db, dag["id"], dag["current_version"]) or {"nodes": [], "edges": []}
    return dag, ver


def _check_pair(ver: dict[str, Any], a: str, b: str) -> None:
    keys = {str(n["key"]) for n in ver.get("nodes") or []}
    if not a or not b or a == b:
        raise HTTPException(422, "from and to must be two different node keys")
    if a not in keys or b not in keys:
        raise HTTPException(422, "from and to must both be nodes of the DAG")


@router.get("/suggestions")
@router.get("/suggestions/")
async def suggestions(
    dag_id: str = Query(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    dag, ver = await _load_dag(ctx, dag_id)
    nodes = ver.get("nodes") or []
    edges = ver.get("edges") or []
    job_ids = sorted({str(n["job_id"]).lower() for n in nodes if n.get("job_id")})
    io_rows: list[dict[str, Any]] = []
    if job_ids:
        io_rows = await ctx.db.fetch(
            "SELECT job_id, fqn, direction, count(DISTINCT query_id) AS n "
            "FROM dag_edge_inference_job_io WHERE job_id = ANY(%s) GROUP BY job_id, fqn, direction",
            job_ids,
        )
    dismissed = await ctx.db.fetch(
        "SELECT from_key, to_key FROM dag_edge_inference_dismissed WHERE dag_id = %s", dag["id"]
    )
    items = suggest(nodes, edges, io_rows, [(r["from_key"], r["to_key"]) for r in dismissed])
    for it in items:
        it["dag_id"] = str(dag["id"])
    return {"items": items, "total": len(items)}


@router.post("/accept")
async def accept(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    dag_id = str(body.get("dag_id") or "")
    a = str(body.get("from") or "")
    b = str(body.get("to") or "")
    dag, ver = await _load_dag(ctx, dag_id)
    await _authz(ctx, str(user), "edit", dag.get("team"))
    _check_pair(ver, a, b)
    edges = [{"from": e["from"], "to": e["to"]} for e in ver.get("edges") or []]
    if {"from": a, "to": b} in edges:
        raise HTTPException(409, f"edge {a} -> {b} already exists")
    svc = _dags_service()
    try:
        await svc.update_dag(ctx, dag["id"], {"edges": [*edges, {"from": a, "to": b}]}, created_by=str(user))
    except Exception as e:
        _map_dag_error(e)
    updated = await svc.get_dag(ctx.db, dag["id"])
    return {
        "dag_id": str(dag["id"]),
        "from": a,
        "to": b,
        "version": updated["current_version"] if updated else None,
    }


@router.post("/dismiss")
async def dismiss(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    dag_id = str(body.get("dag_id") or "")
    a = str(body.get("from") or "")
    b = str(body.get("to") or "")
    dag, ver = await _load_dag(ctx, dag_id)
    await _authz(ctx, str(user), "edit", dag.get("team"))
    _check_pair(ver, a, b)
    await ctx.db.execute(
        "INSERT INTO dag_edge_inference_dismissed (dag_id, from_key, to_key, dismissed_by) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT (dag_id, from_key, to_key) DO NOTHING",
        dag["id"],
        a,
        b,
        str(user),
    )
    return {"dag_id": str(dag["id"]), "from": a, "to": b, "dismissed": True}
