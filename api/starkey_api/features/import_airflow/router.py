"""/api/v1/import_airflow

POST /preview (multipart .py/.sql files) never executes uploaded code; POST /apply creates jobs, DAGs, schedules.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, UploadFile

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx
from . import parse, service

router = APIRouter()

MAX_FILES = 100


@router.post("/preview")
@router.post("/preview/")
async def preview(
    files: list[UploadFile] = File(...), user: str = Depends(current_user)
) -> dict[str, Any]:
    if not files:
        raise HTTPException(422, "upload at least one .py file")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files per import")
    data: dict[str, bytes] = {}
    for f in files:
        name = (f.filename or "upload").replace("\\", "/").lstrip("/")
        data[name] = await f.read(parse.MAX_FILE_BYTES + 1)
    return parse.analyze(data)


@router.post("/apply", status_code=201)
@router.post("/apply/", status_code=201)
async def apply(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        return await service.apply(ctx, body, str(user))
    except service.Conflict as e:
        raise HTTPException(409, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from e
    except ValueError as e:  # includes ImportError_, JobError, DagError, ScheduleError
        raise HTTPException(422, str(e)) from e


@router.get("/batches")
@router.get("/batches/")
@router.get("")
@router.get("/")
async def list_batches(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await service.list_batches(ctx.db)
    items = [{**r, "id": str(r["id"])} for r in rows]
    return {"items": items, "total": len(items)}
