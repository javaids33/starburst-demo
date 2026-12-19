"""HTTP API: /api/v1/pod_freshness/...

GET /current?pod_id        {items, total} latest sample per pod table
GET /history?pod_id&table  {items, total} samples, oldest first (table = name or schema.name)
GET /settings              thresholds
PUT /settings              admin: set lagging_s / stale_s
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx, require_admin

from .service import PodFreshnessService, get_thresholds

router = APIRouter(tags=["pod_freshness"])


class SettingsIn(BaseModel):
    lagging_s: int = Field(ge=1, le=86400)
    stale_s: int = Field(ge=1, le=604800)

    @model_validator(mode="after")
    def _order(self) -> SettingsIn:
        if self.stale_s < self.lagging_s:
            raise ValueError("stale_s must be >= lagging_s")
        return self


@router.get("/current")
@router.get("/current/")
async def current(pod_id: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await PodFreshnessService(ctx).current(pod_id)
    return {"items": items, "total": len(items)}


@router.get("/history")
@router.get("/history/")
async def history(
    pod_id: str = Query(min_length=1),
    table: str | None = None,
    limit: int = Query(1000, ge=1, le=10000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    items = await PodFreshnessService(ctx).history(pod_id, table, limit)
    return {"items": items, "total": len(items)}


@router.get("/settings")
@router.get("/settings/")
async def get_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, int]:
    lagging, stale = await get_thresholds(ctx.db)
    return {"lagging_s": lagging, "stale_s": stale}


@router.put("/settings")
@router.put("/settings/")
async def put_settings(
    body: SettingsIn, ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)
) -> dict[str, int]:
    await ctx.db.execute(
        "INSERT INTO pod_freshness_settings (id, lagging_s, stale_s) VALUES (1, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET lagging_s = EXCLUDED.lagging_s, stale_s = EXCLUDED.stale_s",
        body.lagging_s,
        body.stale_s,
    )
    return {"lagging_s": body.lagging_s, "stale_s": body.stale_s}
