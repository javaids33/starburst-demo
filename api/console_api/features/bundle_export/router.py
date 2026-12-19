"""/api/v1/bundle_export (admin only)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from console_api.core.bundles import providers as sorted_providers
from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin
from console_api.core.sqlsafe import validate_ident

from . import format as fmt
from . import service
from . import trino_util as tu

router = APIRouter(tags=["bundle_export"], dependencies=[Depends(require_admin)])

PREVIEW_MAX = 256 * 1024


class ExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalogs: list[str] = Field(default_factory=list, max_length=200)
    schemas: list[str] = Field(default_factory=list, max_length=2000)
    providers: list[str] = Field(default_factory=list, max_length=100)
    # False: `catalogs` selects only catalog definitions; schemas/ddl/comments cover just `schemas`.
    include_schemas: bool = True
    # Per-provider object filters, e.g. {"jobs": ["nightly"], "managed_mv": []}; passed to providers verbatim.
    objects: dict[str, list[str]] = Field(default_factory=dict)


@router.post("/exports")
@router.post("/exports/")
async def create_export(
    body: ExportIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(require_admin)
) -> dict[str, Any]:
    try:
        return await service.create_export(ctx, body.model_dump(), str(user))
    except service.ExportError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/exports")
@router.get("/exports/")
async def list_exports(ctx: Ctx = Depends(get_ctx), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    items = await service.list_exports(ctx, limit)
    return {"items": items, "total": len(items)}


async def _blob(ctx: Ctx, export_id: str) -> tuple[bytes, dict[str, Any]]:
    try:
        return await service.get_blob(ctx, export_id)
    except service.NotFound as e:
        raise HTTPException(404, "export not found") from e


@router.get("/exports/{export_id}/download")
async def download(export_id: str, ctx: Ctx = Depends(get_ctx)) -> Response:
    blob, row = await _blob(ctx, export_id)
    stamp = row["created_at"].strftime("%Y%m%dT%H%M%SZ") if hasattr(row["created_at"], "strftime") else export_id
    return Response(
        blob,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{ctx.settings.env}-{stamp}.tcbundle"',
                 "X-Bundle-Sha256": str(row["sha256"])},
    )


@router.get("/exports/{export_id}/file")
async def preview_file(export_id: str, path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    blob, _ = await _blob(ctx, export_id)
    try:
        _, files = fmt.read(blob)
    except fmt.BundleFormatError as e:
        raise HTTPException(500, str(e)) from e
    data = files.get(path)
    if data is None:
        raise HTTPException(404, "file not in bundle")
    return {"path": path, "size": len(data), "truncated": len(data) > PREVIEW_MAX,
            "content": data[:PREVIEW_MAX].decode("utf-8", "replace")}


@router.get("/exports/{export_id}/verify")
async def verify_export(export_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    blob, _ = await _blob(ctx, export_id)
    errors = fmt.verify(blob, fmt.bundle_key())
    return {"ok": not errors, "errors": errors}


@router.get("/providers")
@router.get("/providers/")
async def list_providers(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = [{"id": p.id, "order": p.order} for p in sorted_providers(ctx.registry)]
    return {"items": items, "total": len(items), "signing": bool(fmt.bundle_key())}


@router.get("/catalogs")
@router.get("/catalogs/")
async def list_catalogs(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = [c for c in await tu.list_catalogs(ctx) if c not in ("system",)]
    return {"items": [{"name": c} for c in items], "total": len(items)}


@router.get("/catalogs/{catalog}/schemas")
async def list_schemas(catalog: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        validate_ident(catalog)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    items = await tu.list_schemas(ctx, catalog.lower())
    return {"items": [{"name": s} for s in items], "total": len(items)}
