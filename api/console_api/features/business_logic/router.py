"""/api/v1/business_logic"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from ...core.trino import TrinoQueryError
from . import service

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, service.BlError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.BadRequest):
        raise HTTPException(400, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"asset not found: {e.args[0] if e.args else ''}") from e
    if isinstance(e, service.ValidationFailed):
        raise HTTPException(422, {"message": str(e), "diagnostics": e.diagnostics}) from e
    if isinstance(e, TrinoQueryError):
        raise HTTPException(422, f"Trino rejected the statement: {e.error.message}") from e
    raise e


async def _asset(ctx: Ctx, asset_id: str) -> dict[str, Any]:
    try:
        return await service.require_asset(ctx.db, asset_id)
    except service.NotFound as e:
        _raise(e)
        raise


@router.get("/assets")
@router.get("/assets/")
async def list_assets(
    kind: str | None = None, q: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT * FROM business_logic_assets WHERE (%s::text IS NULL OR kind = %s) "
        "AND (%s::text IS NULL OR fqname ILIKE '%%' || %s || '%%') ORDER BY fqname",
        kind, kind, q, q,
    )
    items = [service.shape(r) for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/assets", status_code=201)
@router.post("/assets/", status_code=201)
async def create(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        row = await service.create_asset(ctx, body, str(user))
    except Exception as e:
        _raise(e)
        raise
    return service.shape(row)


@router.get("/assets/{asset_id}")
async def get_one(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    a = await _asset(ctx, asset_id)
    out = service.shape(a)
    versions = await service.list_versions(ctx.db, a["id"])
    out["versions"] = versions
    return out


@router.get("/assets/{asset_id}/versions")
async def versions(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    a = await _asset(ctx, asset_id)
    items = await service.list_versions(ctx.db, a["id"])
    return {"items": items, "total": len(items)}


@router.put("/assets/{asset_id}")
async def update(
    asset_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        row = await service.update_asset(ctx, asset_id, body, str(user))
    except Exception as e:
        _raise(e)
        raise
    return service.shape(row)


@router.delete("/assets/{asset_id}", status_code=204)
async def delete(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> None:
    a = await _asset(ctx, asset_id)
    await ctx.db.execute("DELETE FROM business_logic_assets WHERE id = %s", a["id"])


@router.post("/assets/{asset_id}/validate")
async def validate(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    a = await _asset(ctx, asset_id)
    try:
        return await service.validate_asset(ctx, a)
    except Exception as e:
        _raise(e)
        raise


@router.post("/assets/{asset_id}/deploy")
async def deploy(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> dict[str, Any]:
    a = await _asset(ctx, asset_id)
    try:
        row = await service.deploy_asset(ctx, a, str(user))
    except Exception as e:
        _raise(e)
        raise
    return service.shape(row)


@router.get("/assets/{asset_id}/dependencies")
async def deps(asset_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    a = await _asset(ctx, asset_id)
    try:
        return await service.dependencies(ctx, a)
    except Exception as e:
        _raise(e)
        raise
