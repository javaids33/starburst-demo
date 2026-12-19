"""HTTP API: /api/v1/pod_parity_check/...

POST /run {pod_id, table}   run one parity check now (table = name, schema.name or alias); stores and returns the run
GET  /runs?pod_id&table     {items, total} newest first
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx

from .service import ParityError, PodParityService

router = APIRouter(tags=["pod_parity_check"])


class RunIn(BaseModel):
    pod_id: str = Field(min_length=1)
    table: str = Field(min_length=1)


@router.post("/run")
@router.post("/run/")
async def run_check(body: RunIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return await PodParityService(ctx).run(body.pod_id, body.table)
    except ParityError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/runs")
@router.get("/runs/")
async def list_runs(
    pod_id: str | None = None,
    table: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    items = await PodParityService(ctx).runs(pod_id, table, limit)
    return {"items": items, "total": len(items)}
