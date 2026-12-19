"""/api/v1/mv_groups"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ...core.context import Ctx
from ...core.deps import current_user, effective_run_as, get_ctx, require_admin
from . import service

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, service.GroupError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"group not found: {e.args[0] if e.args else ''}") from e
    try:
        from ..dags.graph import DagError
        from ..dags.service import Conflict as DagConflict
    except Exception:  # pragma: no cover
        raise e from None
    if isinstance(e, DagError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, DagConflict):
        raise HTTPException(409, str(e)) from e
    raise e


async def _existing(ctx: Ctx, group_id: str) -> dict[str, Any]:
    g = await service.get_group(ctx.db, group_id)
    if g is None:
        raise HTTPException(404, f"group not found: {group_id}")
    return g


async def _view(ctx: Ctx, g: dict[str, Any]) -> dict[str, Any]:
    return service.shape(g, await service.target_fqn_of(ctx, g))


@router.get("/groups")
@router.get("/groups/")
async def list_groups(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT * FROM mv_groups_groups ORDER BY name")
    items = [await _view(ctx, r) for r in rows]
    return {"items": items, "total": len(items)}


@router.post("/groups", status_code=201)
@router.post("/groups/", status_code=201)
async def create(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        return await service.create_group(ctx, body, str(user))
    except Exception as e:
        _raise(e)
        raise


@router.get("/groups/for_mv/{mv_id}")
async def for_mv(mv_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    items = await service.groups_for_mv(ctx, mv_id)
    return {"items": items, "total": len(items)}


@router.get("/groups/{group_id}")
async def get_one(group_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _view(ctx, await _existing(ctx, group_id))


@router.put("/groups/{group_id}")
async def update(
    group_id: str, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    await _existing(ctx, group_id)
    try:
        return await service.update_group(ctx, group_id, body)
    except Exception as e:
        _raise(e)
        raise


@router.delete("/groups/{group_id}")
async def delete(group_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> dict[str, Any]:
    await _existing(ctx, group_id)
    await service.delete_group(ctx, group_id)
    return {"deleted": True}


@router.get("/groups/{group_id}/plan")
async def get_plan(group_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    await _existing(ctx, group_id)
    try:
        return await service.plan(ctx, group_id)
    except Exception as e:
        _raise(e)
        raise


@router.get("/groups/{group_id}/status")
async def get_status(group_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    await _existing(ctx, group_id)
    try:
        return await service.status(ctx, group_id)
    except Exception as e:
        _raise(e)
        raise


@router.post("/groups/{group_id}/refresh", status_code=202)
async def refresh(
    group_id: str, body: dict[str, Any] | None = Body(None), ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    await _existing(ctx, group_id)
    run_as = effective_run_as(user, (body or {}).get("run_as"), ctx.settings)
    try:
        return await service.refresh(ctx, group_id, run_as=run_as)
    except Exception as e:
        _raise(e)
        raise
