"""explorer_search HTTP API (mounted at /api/v1/explorer_search).

GET /            ranked search (tag:/owner:/team:/domain: tokens, offset paging); tables, views, columns, saved
GET /status      index counts per object type and the last reindex summary
POST /reindex    full rebuild now (admin)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from . import service

router = APIRouter()


@router.get("/")
async def search_endpoint(
    q: str = Query(..., min_length=1, max_length=200),
    types: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    ctx: Ctx = Depends(get_ctx),
    user: Any = Depends(current_user),
) -> dict[str, Any]:
    try:
        parsed = service.parse_types(types)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return await service.search(ctx, q=q, user=str(user), types=parsed, limit=limit, offset=offset)


@router.get("/status")
async def status_endpoint(ctx: Ctx = Depends(get_ctx), user: Any = Depends(current_user)) -> dict[str, Any]:
    return await service.status(ctx)


@router.post("/reindex")
async def reindex_endpoint(ctx: Ctx = Depends(get_ctx), user: Any = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await service.reindex(ctx)
    except service.CrawlError as e:
        raise HTTPException(502, str(e)) from None
