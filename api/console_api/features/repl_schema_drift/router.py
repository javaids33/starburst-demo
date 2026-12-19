"""/api/v1/repl_schema_drift"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from . import service

router = APIRouter()


@router.post("/check")
@router.post("/check/")
async def check(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        job_id = int(body["job_id"])
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(422, "job_id (integer) is required") from e
    try:
        return await service.check(ctx, job_id)
    except service.NotFound as e:
        raise HTTPException(404, f"job not found: {job_id}") from e
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e


@router.get("/events")
@router.get("/events/")
async def events(job_id: int | None = None, limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                 ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows, total = await service.list_events(ctx, job_id, limit, offset)
    return {"items": rows, "total": total}


@router.get("/policies/{job_id}")
async def get_policy(job_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    if await service._job(ctx, job_id) is None:
        raise HTTPException(404, f"job not found: {job_id}")
    return await service.get_policy(ctx, job_id)


@router.put("/policies/{job_id}", dependencies=[Depends(require_admin)])
async def put_policy(job_id: int, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.put_policy(ctx, job_id, body)
    except service.NotFound as e:
        raise HTTPException(404, f"job not found: {job_id}") from e
    except service.SpecError as e:
        raise HTTPException(422, str(e)) from e
