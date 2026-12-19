"""/api/v1/autocomplete"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx

from . import metadata
from .engine import suggest

router = APIRouter()


@router.get("/suggest")
@router.get("/suggest/")
async def suggest_endpoint(
    prefix: str = "",
    context_sql: str = "",
    cursor: int | None = Query(None, ge=0),
    catalog: str | None = None,
    schema: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> list[dict[str, Any]]:
    # Contract (query_editor): a bare JSON list, not {items,total}.
    return await suggest(
        ctx, str(user), prefix=prefix, context_sql=context_sql, cursor=cursor,
        catalog=catalog or None, schema=schema or None, limit=limit,
    )


@router.post("/refresh")
@router.post("/refresh/")
async def refresh(_: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    metadata.CACHE.clear()
    metadata.USAGE_CACHE.clear()
    return {"status": "ok"}
