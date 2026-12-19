"""/api/v1/bundle_import (admin only)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx, require_admin

from . import service
from .service import ImportError_

router = APIRouter(tags=["bundle_import"], dependencies=[Depends(require_admin)])


def _http(e: ImportError_) -> HTTPException:
    if e.errors:
        return HTTPException(e.status, {"message": str(e), "errors": e.errors})
    return HTTPException(e.status, str(e))


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] = Field(default_factory=list, max_length=20000)
    on_conflict: Literal["skip", "fail"] = "skip"


class PushIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    export_id: str
    env: str


@router.post("/plans")
@router.post("/plans/")
async def create_plan(
    file: UploadFile = File(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)
) -> dict[str, Any]:
    data = await file.read(service.MAX_BUNDLE_BYTES + 1)
    try:
        return await service.create_plan(ctx, data, str(user))
    except ImportError_ as e:
        raise _http(e) from e


@router.get("/plans")
@router.get("/plans/")
async def list_plans(ctx: Ctx = Depends(get_ctx), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    items = await service.list_plans(ctx, limit)
    return {"items": items, "total": len(items)}


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.get_plan(ctx, plan_id)
    except ImportError_ as e:
        raise _http(e) from e


@router.post("/plans/{plan_id}/replan")
async def replan(plan_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.replan(ctx, plan_id)
    except ImportError_ as e:
        raise _http(e) from e


@router.post("/plans/{plan_id}/secrets")
async def post_secrets(plan_id: str, body: dict[str, str], ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.store_secrets(ctx, plan_id, body)
    except ImportError_ as e:
        raise _http(e) from e


@router.post("/plans/{plan_id}/apply")
async def apply(plan_id: str, body: ApplyIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.apply_plan(ctx, plan_id, body.item_ids, body.on_conflict)
    except ImportError_ as e:
        raise _http(e) from e


@router.get("/plans/{plan_id}/results")
async def results(plan_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        items = await service.get_results(ctx, plan_id)
    except ImportError_ as e:
        raise _http(e) from e
    return {"items": items, "total": len(items)}


@router.post("/push")
@router.post("/push/")
async def push(body: PushIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await service.push(ctx, body.export_id, body.env, str(user))
    except ImportError_ as e:
        raise _http(e) from e
