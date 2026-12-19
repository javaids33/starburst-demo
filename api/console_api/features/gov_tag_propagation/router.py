"""/api/v1/gov_tag_propagation"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin
from console_api.core.sqlsafe import split_fqn

from .propagate import KEY, get_settings, reconcile

router = APIRouter()


class SettingsBody(BaseModel):
    strict: bool | None = None
    max_depth: int | None = Field(default=None, ge=1, le=10)


@router.get("/provenance")
async def provenance(fqn: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        f = ".".join(split_fqn(fqn))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    items = await ctx.db.fetch(
        "SELECT fqn, key, origin_fqn, path, transform FROM gov_tag_propagation_provenance "
        "WHERE fqn = %s ORDER BY key, origin_fqn", f)
    return {"fqn": f, "items": items, "total": len(items)}


@router.post("/run", dependencies=[Depends(require_admin)])
async def run_now(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await reconcile(ctx)


@router.get("/settings")
async def read_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await get_settings(ctx.db)


@router.put("/settings", dependencies=[Depends(require_admin)])
async def update_settings(body: SettingsBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    cur = await get_settings(ctx.db)
    strict = cur["strict"] if body.strict is None else body.strict
    depth = cur["max_depth"] if body.max_depth is None else body.max_depth
    await ctx.db.execute(
        "INSERT INTO gov_tag_propagation_settings (id, strict, max_depth) VALUES (1, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET strict = EXCLUDED.strict, max_depth = EXCLUDED.max_depth", strict, depth)
    return {"strict": strict, "max_depth": depth}


__all__ = ["router", "KEY"]
