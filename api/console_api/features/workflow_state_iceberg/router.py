from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, require_admin
from ...core.trino import TrinoQueryError
from . import service, store

router = APIRouter(tags=["workflow_state_iceberg"])


class RestoreBody(BaseModel):
    workflow_id: str
    version: int
    workflow_type: str | None = None


def _need_trino(ctx: Ctx) -> None:
    if ctx.trino is None:
        raise HTTPException(503, "Trino is unavailable")


def _trino_http(e: TrinoQueryError) -> HTTPException:
    msg = e.error.message
    if "snapshot" in msg.lower() or "does not exist" in msg.lower() or "not found" in msg.lower():
        return HTTPException(404, msg)
    return HTTPException(502, msg)


@router.get("")
@router.get("/")
async def status(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch("SELECT source, value, updated_at FROM workflow_state_iceberg_watermarks ORDER BY source")
    return {"cluster_id": ctx.settings.env, "schema": f"{store.CATALOG}.{store.SCHEMA}", "items": rows,
            "total": len(rows)}


@router.post("/import", dependencies=[Depends(require_admin)])
@router.post("/import/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def import_(cluster_id: str | None = None, ctx: Ctx = Depends(get_ctx),
                  user: str = Depends(current_user)) -> dict[str, Any]:
    _need_trino(ctx)
    try:
        return await service.import_definitions(ctx, cluster_id, str(user))
    except TrinoQueryError as e:
        raise _trino_http(e) from e


@router.get("/history/{workflow_id:path}")
async def history(workflow_id: str, as_of: str | None = None, workflow_type: str | None = None,
                  cluster_id: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    _need_trino(ctx)
    try:
        return await service.history(ctx, workflow_id, workflow_type, as_of, cluster_id)
    except service.WsiError as e:
        raise HTTPException(422, str(e)) from e
    except TrinoQueryError as e:
        raise _trino_http(e) from e


@router.post("/restore", dependencies=[Depends(require_admin)])
@router.post("/restore/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def restore(body: RestoreBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    _need_trino(ctx)
    try:
        return await service.restore(ctx, body.workflow_id, body.version, body.workflow_type, str(user))
    except service.NotFound as e:
        raise HTTPException(404, str(e.args[0])) from e
    except service.Ambiguous as e:
        raise HTTPException(409, str(e)) from e
    except TrinoQueryError as e:
        raise _trino_http(e) from e
    except ValueError as e:  # JobError / DagError / MvError are ValueErrors
        raise HTTPException(422, str(e)) from e
    except Exception as e:
        if type(e).__name__ == "Conflict":  # generated / duplicate workflow
            raise HTTPException(409, str(e)) from e
        raise


@router.post("/maintain", dependencies=[Depends(require_admin)])
@router.post("/maintain/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def maintain(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    _need_trino(ctx)
    return await service.maintain(ctx)
