"""/api/v1/gov_inventory"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx

from .service import LEVELS, crawl

router = APIRouter()


@router.get("/objects")
@router.get("/objects/", include_in_schema=False)
async def list_objects(
    level: str | None = Query(None),
    catalog: str | None = Query(None),
    q: str | None = Query(None, description="substring of the fqn, case-insensitive"),
    untagged: bool = Query(False, description="only objects with no tag and no non-empty contact row"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    if level is not None and level not in LEVELS:
        raise HTTPException(422, f"level must be one of {', '.join(LEVELS)}")
    source = "gov_inventory_untagged" if untagged else "gov_inventory_objects"
    where: list[str] = []
    args: list[Any] = []
    if level:
        where.append("level = %s")
        args.append(level)
    if catalog:
        where.append("catalog = %s")
        args.append(catalog.lower())
    if q:
        where.append("strpos(fqn, %s) > 0")
        args.append(q.lower())
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total_row = await ctx.db.fetchrow(f"SELECT count(*) AS n FROM {source}{clause}", *args)
    items = await ctx.db.fetch(
        f"SELECT fqn, level, catalog, schema_name, table_name, column_name, data_type, trino_comment, "
        f"last_seen_at, dropped FROM {source}{clause} ORDER BY fqn LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": items, "total": int(total_row["n"]) if total_row else 0, "limit": limit, "offset": offset}


@router.post("/refresh")
@router.post("/refresh/", include_in_schema=False)
async def refresh(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    summary = await crawl(ctx)
    return summary.to_dict()
