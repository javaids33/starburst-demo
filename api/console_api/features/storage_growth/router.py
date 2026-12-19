"""HTTP API for storage_growth, mounted at /api/v1/storage_growth.

GET  /series?level=catalog|schema|table&catalog&schema&table&days=30   per-sample totals over the scope
GET  /top?by=bytes|growth_7d&limit=20                                  largest or fastest-growing tables
POST /sample                                                           admin: run a sampler pass now
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .service import sample_all, series, series_point, top

router = APIRouter()


@router.get("/series")
async def get_series(
    level: Literal["catalog", "schema", "table"] = Query("catalog"),
    catalog: str | None = None,
    schema: str | None = None,
    table: str | None = None,
    days: int = Query(30, ge=1, le=365),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    if not catalog:
        raise HTTPException(400, "catalog is required")
    if level in ("schema", "table") and not schema:
        raise HTTPException(400, "schema is required for level=" + level)
    if level == "table" and not table:
        raise HTTPException(400, "table is required for level=table")
    rows = await series(ctx.db, level, catalog, schema, table, days)
    return {
        "level": level,
        "catalog": catalog,
        "schema": schema if level != "catalog" else None,
        "table": table if level == "table" else None,
        "days": days,
        "points": [series_point(r) for r in rows],
    }


@router.get("/top")
async def get_top(
    by: Literal["bytes", "growth_7d"] = Query("bytes"),
    limit: int = Query(20, ge=1, le=200),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    items, total = await top(ctx.db, by, limit)
    return {"items": items, "total": total, "by": by, "limit": limit}


@router.post("/sample")
async def sample_now(ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)) -> dict[str, Any]:
    result = await sample_all(ctx)
    if result.get("error"):
        raise HTTPException(503, f"trino unavailable: {result['error']}")
    return result
