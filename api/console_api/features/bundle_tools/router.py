"""/api/v1/bundle_tools (admin only): checklist for a stored bundle, and diff between bundles or a live export."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from . import service

router = APIRouter(tags=["bundle_tools"], dependencies=[Depends(require_admin)])


class LiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalogs: list[str] = Field(default_factory=list, max_length=200)
    schemas: list[str] = Field(default_factory=list, max_length=2000)
    providers: list[str] = Field(default_factory=list, max_length=100)


class SideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    export_id: str | None = None
    live: LiveIn | None = None


class DiffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left: SideIn
    right: SideIn


@router.get("/checklist/{export_id}")
async def get_checklist(export_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.checklist(ctx, export_id)
    except service.NotFound as e:
        raise HTTPException(404, "export not found") from e
    except service.ToolError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/diff")
@router.post("/diff/")
async def post_diff(body: DiffIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await service.diff(ctx, body.left.model_dump(), body.right.model_dump())
    except service.NotFound as e:
        raise HTTPException(404, f"export not found: {e}") from e
    except service.ToolError as e:
        raise HTTPException(422, str(e)) from e
