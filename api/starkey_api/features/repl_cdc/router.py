"""/api/v1/repl_cdc"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from . import config, connect, engine, service

router = APIRouter()
_tasks: set[asyncio.Task[Any]] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _http(e: Exception) -> HTTPException:
    if isinstance(e, service.SpecError):
        return HTTPException(422, str(e))
    if isinstance(e, service.Conflict):
        return HTTPException(409, str(e))
    if isinstance(e, service.NotFound):
        return HTTPException(404, f"job not found: {e.args[0] if e.args else ''}")
    return HTTPException(500, str(e))


async def _job(ctx: Ctx, job_id: int) -> dict[str, Any]:
    job = await service.get(ctx, job_id)
    if job is None:
        raise HTTPException(404, f"job not found: {job_id}")
    return job


@router.get("/jobs")
@router.get("/jobs/", include_in_schema=False)
async def list_jobs(limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows, total = await service.list_jobs(ctx, limit, offset)
    return {"items": [await service.with_offsets(ctx, r) for r in rows], "total": total}


@router.post("/jobs", status_code=201)
@router.post("/jobs/", status_code=201, include_in_schema=False)
async def create_job(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                     user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        return await service.create(ctx, body, created_by=str(user))
    except (service.SpecError, service.Conflict) as e:
        raise _http(e) from e


@router.get("/jobs/{job_id}")
async def get_job(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    job = await service.with_offsets(ctx, await _job(ctx, job_id))
    conn: dict[str, Any] | None = None
    if job.get("connector_name"):
        try:
            conn = await connect.status(config.load(), job["connector_name"])
        except connect.ConnectError as e:
            conn = {"name": job["connector_name"], "state": "UNKNOWN", "error": str(e)}
    return {**job, "connector": conn}


@router.put("/jobs/{job_id}")
@router.patch("/jobs/{job_id}")
async def update_job(job_id: int, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                     user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        row = await service.update(ctx, job_id, body)
    except (service.SpecError, service.Conflict, service.NotFound) as e:
        raise _http(e) from e
    engine.forget(job_id)
    return row


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> None:
    job = await service.delete(ctx, job_id)
    if job is None:
        raise HTTPException(404, f"job not found: {job_id}")
    _spawn(engine.teardown(ctx, config.load(), job))


@router.get("/jobs/{job_id}/lag")
async def job_lag(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    job = await _job(ctx, job_id)
    return await engine.lag(ctx, config.load(), job)


@router.get("/jobs/{job_id}/runs")
async def job_runs(job_id: int, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                   ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    await _job(ctx, job_id)
    rows, total = await service.list_runs(ctx, job_id, limit, offset)
    return {"items": rows, "total": total}


@router.post("/jobs/{job_id}/poll")
async def poll_now(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    """Run one tick now (setup + at most one batch) instead of waiting for the worker."""
    job = await _job(ctx, job_id)
    if not job["enabled"]:
        raise HTTPException(409, "job is disabled")
    result = await engine.poll_job(ctx, config.load(), job["id"], trigger="manual")
    if result is None:
        raise HTTPException(409, "a batch for this job is already running")
    return result


@router.post("/jobs/{job_id}/reset-offsets", dependencies=[Depends(require_admin)])
async def reset_offsets(job_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Forget the stored offsets: the next batch replays the whole topic (safe: the MERGE is idempotent)."""
    try:
        return await service.reset_offsets(ctx, job_id)
    except service.NotFound as e:
        raise _http(e) from e
