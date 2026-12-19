"""/api/v1/catalog_as_code (admin only): export the catalog into a git repository and compare versions."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from . import service

router = APIRouter(tags=["catalog_as_code"], dependencies=[Depends(require_admin)])


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalogs: list[str] = Field(default_factory=list, max_length=50)
    schemas: list[str] = Field(default_factory=list, max_length=2000)


class ExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Scope = Field(default_factory=Scope)
    message: str | None = Field(default=None, max_length=2000)


def _wrap(e: Exception) -> HTTPException:
    if isinstance(e, service.NotFound):
        return HTTPException(404, f"not found: {e}")
    return HTTPException(422, str(e))


@router.post("/export")
async def export(body: ExportIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await service.export(ctx, body.scope.model_dump(), body.message, str(user))
    except (service.ExportError, service.NotFound) as e:
        raise _wrap(e) from e


@router.get("/history")
async def history(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
    return await service.history(limit)


@router.get("/diff")
async def diff(
    from_: str = Query(..., alias="from"), to: str = Query("live"),
    ctx: Ctx = Depends(get_ctx), diffs: bool = Query(True),
) -> dict[str, Any]:
    try:
        return await service.diff(ctx, from_, to, diffs)
    except (service.ExportError, service.NotFound) as e:
        raise _wrap(e) from e


@router.get("/drift")
async def drift(ctx: Ctx = Depends(get_ctx), fresh: bool = Query(False)) -> dict[str, Any]:
    try:
        return await service.drift(ctx, fresh)
    except (service.ExportError, service.NotFound) as e:
        raise _wrap(e) from e


@router.get("/files/{ref}")
async def files(ref: str) -> dict[str, Any]:
    try:
        return await service.files(ref)
    except service.NotFound as e:
        raise _wrap(e) from e


@router.get("/file/{ref}")
async def file(ref: str, path: str) -> dict[str, Any]:
    try:
        return {"ref": ref, "path": path, "content": await service.file_content(ref, path)}
    except service.NotFound as e:
        raise _wrap(e) from e


@router.get("/download/{ref}")
async def download(ref: str) -> Response:
    try:
        blob, c = await service.download(ref)
    except service.NotFound as e:
        raise _wrap(e) from e
    return Response(
        blob, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="catalog-{c.sha[:8]}.zip"', "X-Commit": c.sha},
    )
