"""/api/v1/repl_jobs"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx, require_admin
from . import engine, service

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, service.SpecError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"job not found: {e.args[0] if e.args else ''}") from e
    raise e


async def _job(ctx: Ctx, job_id: int) -> dict[str, Any]:
    job = await service.get(ctx, job_id)
    if job is None:
        raise HTTPException(404, f"job not found: {job_id}")
    return job


@router.get("/jobs")
@router.get("/jobs/")
async def list_jobs(limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows, total = await service.list_jobs(ctx, limit, offset)
    return {"items": rows, "total": total}


@router.post("/jobs", status_code=201)
@router.post("/jobs/", status_code=201, include_in_schema=False)
async def create_job(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                     user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        return await service.create(ctx, body, created_by=str(user))
    except (service.SpecError, service.Conflict) as e:
        _raise(e)
        raise


@router.get("/jobs/{job_id}")
async def get_job(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _job(ctx, job_id)


@router.put("/jobs/{job_id}")
@router.patch("/jobs/{job_id}")
async def update_job(job_id: int, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                     user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        return await service.update(ctx, job_id, body)
    except (service.SpecError, service.Conflict, service.NotFound) as e:
        _raise(e)
        raise


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> None:
    if not await service.delete(ctx, job_id):
        raise HTTPException(404, f"job not found: {job_id}")


@router.post("/jobs/{job_id}/run", status_code=202)
async def run_job(job_id: int, wait: bool = False, body: dict[str, Any] | None = Body(None),
                  ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    job = await _job(ctx, job_id)
    if not job["enabled"]:
        raise HTTPException(409, "job is disabled")
    if job.get("paused_reason"):
        raise HTTPException(409, f"job is paused: {job['paused_reason']}")
    run_as = effective_run_as(user, (body or {}).get("run_as"), ctx.settings)
    if wait:
        row = await engine.run_job(ctx, job["id"], "manual", run_as)
        return {"run_id": str(row["id"]) if row else None, "run": row}
    run_id = await engine.start_run(ctx, job["id"], "manual", run_as)
    return {"run_id": run_id, "status": "queued"}


@router.get("/jobs/{job_id}/runs")
async def list_runs(job_id: int, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    await _job(ctx, job_id)
    rows, total = await service.list_runs(ctx, job_id, limit, offset)
    return {"items": rows, "total": total}


@router.post("/jobs/{job_id}/reset-watermark", dependencies=[Depends(require_admin)])
async def reset_watermark(job_id: int, body: dict[str, Any] | None = Body(None),
                          ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.reset_watermark(ctx, job_id, (body or {}).get("watermark"))
    except service.NotFound as e:
        _raise(e)
        raise


@router.post("/jobs/{job_id}/pause")
async def pause_job(job_id: int, body: dict[str, Any] | None = Body(None), ctx: Ctx = Depends(get_ctx),
                    user: str = Depends(current_user)) -> dict[str, Any]:
    reason = str((body or {}).get("reason") or f"paused by {user}")
    try:
        return await service.set_paused(ctx, job_id, reason)
    except service.NotFound as e:
        _raise(e)
        raise


@router.post("/jobs/{job_id}/resume")
async def resume_job(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        return await service.set_paused(ctx, job_id, None)
    except service.NotFound as e:
        _raise(e)
        raise
