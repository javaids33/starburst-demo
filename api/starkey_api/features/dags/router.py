"""/api/v1/dags"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx
from . import engine, service
from .graph import DagError

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, DagError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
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


def _ser(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (str(v) if k in ("id", "dag_id", "run_id") else v) for k, v in row.items()}


async def _dag_view(ctx: Ctx, dag: dict[str, Any]) -> dict[str, Any]:
    ver = await service.get_version(ctx.db, dag["id"], dag["current_version"]) or {}
    last = await ctx.db.fetchrow(
        "SELECT run_id AS id, state, finished_at FROM dags_runs_v WHERE dag_id = %s ORDER BY started_at DESC LIMIT 1",
        dag["id"],
    )
    return {**_ser(dag), "nodes": ver.get("nodes") or [], "edges": ver.get("edges") or [],
            "last_run": last and _ser(last)}


async def _get_or_404(ctx: Ctx, dag_id: str) -> dict[str, Any]:
    dag = await service.get_dag(ctx.db, dag_id)
    if dag is None:
        raise HTTPException(404, f"not found: {dag_id}")
    return dag


@router.get("/dags")
@router.get("/dags/")
async def list_dags(
    team: str | None = None, q: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT d.*, (SELECT state FROM dags_runs r WHERE r.dag_id = d.id ORDER BY started_at DESC LIMIT 1) "
        "AS last_state FROM dags_dags d WHERE (%s::text IS NULL OR team = %s) "
        "AND (%s::text IS NULL OR name ILIKE '%%' || %s || '%%') ORDER BY name",
        team, team, q, q,
    )
    items = [_ser(r) for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/dags", status_code=201)
@router.post("/dags/", status_code=201)
async def create(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    spec = {**body, "generated": False}
    spec.pop("generated_by", None)
    spec.setdefault("owner", str(user))
    await _authz(ctx, user, "edit", spec.get("team"))
    try:
        did = await service.create_dag(ctx, spec, created_by=str(user))
    except Exception as e:
        _raise(e)
    return await _dag_view(ctx, await _get_or_404(ctx, did))


@router.get("/dags/{dag_id}")
async def get_one(dag_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _dag_view(ctx, await _get_or_404(ctx, dag_id))


@router.put("/dags/{dag_id}")
async def update(
    dag_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    dag = await _get_or_404(ctx, dag_id)
    await _authz(ctx, user, "edit", dag.get("team"))
    try:
        res = await service.update_dag(ctx, dag["id"], body, created_by=str(user))
    except Exception as e:
        _raise(e)
    return {**await _dag_view(ctx, await _get_or_404(ctx, res["id"])), "version": res["version"]}


@router.delete("/dags/{dag_id}")
async def delete(dag_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    dag = await _get_or_404(ctx, dag_id)
    await _authz(ctx, user, "edit", dag.get("team"))
    try:
        await service.delete_dag(ctx, dag["id"])
    except Exception as e:
        _raise(e)
    return {"deleted": True}


@router.get("/dags/{dag_id}/versions")
async def versions(dag_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    dag = await _get_or_404(ctx, dag_id)
    rows = await ctx.db.fetch("SELECT * FROM dags_versions WHERE dag_id = %s ORDER BY version DESC", dag["id"])
    return {"items": [_ser(r) for r in rows], "total": len(rows)}


@router.post("/dags/{dag_id}/run", status_code=202)
async def run(
    dag_id: str, body: dict[str, Any] | None = Body(default=None), ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    body = body or {}
    dag = await _get_or_404(ctx, dag_id)
    await _authz(ctx, user, "run", dag.get("team"))
    try:
        rid = await service.start_run(
            ctx, dag["id"], "manual", body.get("params") or {}, effective_run_as(user, body.get("run_as")),
            body.get("only_nodes"),
        )
    except Exception as e:
        _raise(e)
    return {"run_id": rid, "id": rid, "state": "running"}


@router.post("/dags/{dag_id}/plan")
async def plan(
    dag_id: str, body: dict[str, Any] | None = Body(default=None), ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    dag = await _get_or_404(ctx, dag_id)
    try:
        return await service.plan(ctx, dag["id"], (body or {}).get("only_nodes"))
    except Exception as e:
        _raise(e)
        raise


@router.get("/runs")
@router.get("/runs/")
async def list_runs(
    dag_id: str | None = None, state: str | None = None, limit: int = Query(100, ge=1, le=1000),
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    did = None
    if dag_id:
        did = (await _get_or_404(ctx, dag_id))["id"]
    rows = await ctx.db.fetch(
        "SELECT * FROM dags_runs_v WHERE (%s::uuid IS NULL OR dag_id = %s) AND (%s::text IS NULL OR state = %s) "
        "ORDER BY started_at DESC LIMIT %s",
        did, did, state, state, limit,
    )
    return {"items": [_ser(r) for r in rows], "total": len(rows)}


async def _run_or_404(ctx: Ctx, run_id: str) -> dict[str, Any]:
    run = await service.get_run(ctx, run_id)
    if run is None:
        raise HTTPException(404, f"not found: {run_id}")
    return run


@router.get("/runs/{run_id}")
async def get_run(run_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return _ser(await _run_or_404(ctx, run_id))


async def _team_of(ctx: Ctx, run: dict[str, Any]) -> str | None:
    return run.get("team")


@router.post("/runs/{run_id}/retry_failed")
async def retry_failed(
    run_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    run = await _run_or_404(ctx, run_id)
    await _authz(ctx, user, "run", await _team_of(ctx, run))
    try:
        keys = await engine.retry_failed(ctx, run["run_id"])
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"run_id": str(run["run_id"]), "retried": keys, "state": "running"}


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    run = await _run_or_404(ctx, run_id)
    await _authz(ctx, user, "run", await _team_of(ctx, run))
    if not await engine.cancel_run(ctx, run["run_id"]):
        raise HTTPException(409, f"run is already {run['state']}")
    return {"run_id": str(run["run_id"]), "state": "cancelled"}
