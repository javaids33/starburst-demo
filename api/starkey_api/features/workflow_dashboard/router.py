"""GET /api/v1/workflow_dashboard/summary?window=24h"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx

from .summary import MAX_WINDOW_DAYS, build_summary

router = APIRouter()


@router.get("/summary")
async def summary(
    window: str = Query("24h", max_length=40, description="1h, 24h, 7d, 30d or an ISO-8601 timestamp"),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        return await build_summary(ctx, window)
    except ValueError as e:
        raise HTTPException(400, f"{e}; window is limited to {MAX_WINDOW_DAYS} days") from e
