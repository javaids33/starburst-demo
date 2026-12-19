"""/api/v1/gov_comment_sync"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin
from console_api.core.sqlsafe import split_fqn

from .service import GLOBAL, CommentSync

router = APIRouter()


class SettingsBody(BaseModel):
    enabled: bool
    fqn: str | None = None  # omitted = global default


class SyncBody(BaseModel):
    fqn: str | None = None
    dry_run: bool = False


@router.get("/settings")
@router.get("/settings/", include_in_schema=False)
async def get_settings(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT fqn, enabled, updated_by, updated_at FROM gov_comment_sync_settings ORDER BY fqn")
    default = next((bool(r["enabled"]) for r in rows if r["fqn"] == GLOBAL), False)
    items = [r for r in rows if r["fqn"] != GLOBAL]
    return {"default_enabled": default, "items": items, "total": len(items)}


@router.put("/settings", dependencies=[Depends(require_admin)])
@router.put("/settings/", include_in_schema=False, dependencies=[Depends(require_admin)])
async def put_settings(
    body: SettingsBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    if body.fqn:
        try:
            split_fqn(body.fqn)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    await CommentSync(ctx).set_enabled(body.fqn, body.enabled, str(user))
    return {"fqn": (body.fqn or GLOBAL).lower(), "enabled": body.enabled}


@router.post("/sync", dependencies=[Depends(require_admin)])
@router.post("/sync/", include_in_schema=False, dependencies=[Depends(require_admin)])
async def sync(body: SyncBody | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    body = body or SyncBody()
    if ctx.trino is None:
        raise HTTPException(503, "trino unavailable")
    prefix = None
    if body.fqn:
        try:
            prefix = ".".join(split_fqn(body.fqn))
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    return await CommentSync(ctx).sync(prefix, body.dry_run)


@router.get("/drift")
@router.get("/drift/", include_in_schema=False)
async def drift(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    if ctx.trino is None:
        raise HTTPException(503, "trino unavailable")
    items = await CommentSync(ctx).drift()
    return {"items": items, "total": len(items)}
