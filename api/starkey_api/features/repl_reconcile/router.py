"""/api/v1/repl_reconcile"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx, is_admin, require_admin
from . import engine

router = APIRouter()


@router.post("/run", status_code=201)
@router.post("/run/", status_code=201, include_in_schema=False)
async def run(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
              user: str = Depends(current_user)) -> dict[str, Any]:
    mode = str(body.get("mode") or "counts")
    apply_deletes = bool(body.get("apply_deletes", False))
    if body.get("job_id") is None:
        raise HTTPException(422, "job_id is required")
    if apply_deletes and not is_admin(user, ctx.settings):
        raise HTTPException(403, "apply_deletes is admin only")
    try:
        job = await engine.get_job(ctx, int(body["job_id"]))
    except engine.JobNotFound:
        raise HTTPException(404, f"job not found: {body['job_id']}") from None
    except (engine.ReconcileError, ValueError) as e:
        raise HTTPException(422, str(e)) from e
    try:
        return await engine.reconcile(ctx, job, mode, apply_deletes,
                                      effective_run_as(user, body.get("run_as"), ctx.settings))
    except engine.ReconcileError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/runs")
@router.get("/runs/")
async def list_runs(job_id: int | None = None, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    where, args = ("WHERE job_id = %s", [job_id]) if job_id is not None else ("", [])
    rows = await ctx.db.fetch(
        f"SELECT * FROM repl_reconcile_runs {where} ORDER BY ran_at DESC, id DESC LIMIT %s OFFSET %s",
        *args, limit, offset)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM repl_reconcile_runs {where}", *args)
    return {"items": rows, "total": int(total or 0)}


@router.get("/settings")
@router.get("/settings/")
async def list_settings(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT job_id, nightly FROM repl_reconcile_settings ORDER BY job_id")
    return {"items": rows, "total": len(rows)}


@router.put("/settings/{job_id}", dependencies=[Depends(require_admin)])
async def set_settings(job_id: int, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        await engine.get_job(ctx, job_id)
    except engine.JobNotFound:
        raise HTTPException(404, f"job not found: {job_id}") from None
    row = await ctx.db.fetchrow(
        "INSERT INTO repl_reconcile_settings (job_id, nightly) VALUES (%s, %s) "
        "ON CONFLICT (job_id) DO UPDATE SET nightly = EXCLUDED.nightly RETURNING job_id, nightly",
        job_id, bool(body.get("nightly", False)))
    return row or {}
