"""GET /api/v1/obs_dashboard/overview?since=24h"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx

from .overview import MAX_RANGE_DAYS, build_overview

router = APIRouter()


@router.get("/overview")
async def overview(
    since: str = Query("24h", max_length=40, description="1h, 24h, 7d, 30d or an ISO-8601 timestamp"),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        return await build_overview(ctx, since)
    except ValueError as e:
        raise HTTPException(400, f"{e}; range is limited to {MAX_RANGE_DAYS} days") from e
