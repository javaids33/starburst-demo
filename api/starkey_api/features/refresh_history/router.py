from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx
from starkey_api.core.timeparse import parse_since

from . import service

router = APIRouter(tags=["refresh_history"])

STATUSES = {"succeeded", "failed", "cancelled", "running", "queued"}


@router.get("/runs")
@router.get("/runs/")
async def list_runs(
    target: str | None = None,
    status: str | None = None,
    since: str | None = None,
    limit: int = Query(500, ge=1, le=5000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    if status and status not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    try:
        since_dt = parse_since(since) if since else None
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    runs = await service.collect(ctx, target=target, status=status, since=since_dt)
    return {"items": runs[:limit], "total": len(runs)}


@router.get("/jobs")
@router.get("/jobs/")
async def list_jobs(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await service.jobs(ctx)
    return {"items": items, "total": len(items)}
