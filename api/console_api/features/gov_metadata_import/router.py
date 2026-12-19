"""/api/v1/gov_metadata_import"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile

from console_api.core.context import Ctx
from console_api.core.deps import User, current_user, get_ctx, is_admin

from .service import ParseError, ServiceUnavailable, export_rows, resolve_format, run_import, to_csv, to_yaml

router = APIRouter()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("/import")
async def import_metadata(
    file: UploadFile = File(...),
    format_: str | None = Query(None, alias="format"),
    dry_run: bool = Query(False),
    overwrite: bool = Query(False),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Import tags and contacts. dry_run writes nothing. overwrite replaces manual values (admin only)."""
    if overwrite and not is_admin(user, ctx.settings):
        raise HTTPException(403, "overwriting manual values is admin only")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file is larger than 10 MB")
    try:
        fmt = resolve_format(format_, file.filename)
        return await run_import(ctx, data, fmt=fmt, dry_run=dry_run, overwrite=overwrite, actor=str(user))
    except ParseError as e:
        raise HTTPException(422, str(e)) from e
    except ServiceUnavailable as e:
        raise HTTPException(503, str(e)) from e


@router.get("/export")
async def export_metadata(format_: str = Query("yaml", alias="format"), ctx: Ctx = Depends(get_ctx)) -> Response:
    """Every object with a contact or tag, in the import format (yaml or csv)."""
    fmt = format_.strip().lower()
    rows = await export_rows(ctx)
    if fmt == "yaml":
        return Response(
            content=to_yaml(rows),
            media_type="text/yaml; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="console-tags.yaml"'},
        )
    if fmt == "csv":
        return Response(
            content=to_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="console-tags.csv"'},
        )
    raise HTTPException(422, "format must be yaml or csv")
