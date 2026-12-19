"""/api/v1/import_sql: preview a SQL import (zip or JSON files) and apply it as jobs plus a DAG."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx
from . import parse as P
from . import service

router = APIRouter()


def _opt(v: Any) -> str | None:
    return str(v).strip() or None if v is not None else None


@router.post("/preview")
@router.post("/preview/")
async def preview(request: Request, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    q = request.query_params
    catalog, schema, source = _opt(q.get("default_catalog")), _opt(q.get("default_schema")), _opt(q.get("source_name"))
    warnings: list[str] = []
    ctype = request.headers.get("content-type", "")
    try:
        if ctype.startswith("multipart/"):
            form = await request.form()
            upload = form.get("file")
            if upload is None or isinstance(upload, str):
                raise P.ImportError_("multipart upload needs a 'file' field containing a zip")
            data = await upload.read()
            files, warnings = P.files_from_zip(data)
            if not files:
                raise P.ImportError_("the zip contains no .sql files")
            catalog = _opt(form.get("default_catalog")) or catalog
            schema = _opt(form.get("default_schema")) or schema
            source = _opt(form.get("source_name")) or source or _opt(getattr(upload, "filename", None))
        else:
            try:
                body = await request.json()
            except ValueError as e:
                raise P.ImportError_("body must be JSON [{path, sql}] or a zip upload") from e
            if isinstance(body, dict):
                catalog = _opt(body.get("default_catalog")) or catalog
                schema = _opt(body.get("default_schema")) or schema
                source = _opt(body.get("source_name")) or source
                body = body.get("files")
            files = P.clean_files(body)
        return await service.store_preview(ctx, files, source, catalog, schema, str(user), warnings)
    except P.ImportError_ as e:
        raise HTTPException(422, str(e)) from e


@router.post("/apply", status_code=201)
@router.post("/apply/", status_code=201)
async def apply(
    body: dict[str, Any] | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    body = body or {}
    if not body.get("batch_id"):
        raise HTTPException(422, "batch_id is required")
    try:
        return await service.apply(
            ctx, body["batch_id"], body.get("renames"), str(user), _opt(body.get("team")), body.get("dag_name")
        )
    except service.NotFound as e:
        raise HTTPException(404, f"batch not found: {body['batch_id']}") from e
    except service.Unavailable as e:
        raise HTTPException(503, str(e)) from e
    except service.Conflict as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:  # jobs/dags services raise their own Conflict classes
        if type(e).__name__ == "Conflict":
            raise HTTPException(409, str(e)) from e
        raise


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        b = await service.get_batch(ctx.db, batch_id)
    except service.NotFound as e:
        raise HTTPException(404, f"batch not found: {batch_id}") from e
    return {"batch_id": str(b["id"]), "source_name": b["source_name"], "applied": b["applied"], **b["proposal"]}
