"""HTTP API for storage_bucket_usage, mounted at /api/v1/storage_bucket_usage.

GET  /buckets                           latest total per bucket
GET  /series?bucket&prefix&days=30      per-sample totals for a bucket (or a prefix within it)
GET  /orphans                           orphan candidates with generated (never executed) remove_orphan_files SQL
POST /sample                            admin: scan the buckets now
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from . import service

router = APIRouter()


@router.get("/buckets")
async def get_buckets(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    items = await service.buckets(ctx.db)
    return {"items": items, "total": len(items)}


@router.get("/series")
async def get_series(
    bucket: str | None = None,
    prefix: str | None = None,
    days: int = Query(30, ge=1, le=365),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    if not bucket:
        raise HTTPException(400, "bucket is required")
    points = await service.series(ctx.db, bucket, prefix, days)
    return {"bucket": bucket, "prefix": prefix, "days": days, "points": points}


@router.get("/orphans")
async def get_orphans(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    items = await service.orphans(ctx.db)
    return {
        "items": items,
        "total": len(items),
        "total_orphan_bytes": sum(i["orphan_bytes"] for i in items),
        "executed": False,
    }


@router.post("/sample")
async def sample_now(ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)) -> dict[str, Any]:
    result = await service.sample_all(ctx)
    if result.get("error"):
        raise HTTPException(503, f"object store unavailable: {result['error']}")
    return result
