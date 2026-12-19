"""HTTP API for metrics_export, mounted at /api/v1/metrics_export.

GET /prometheus   text exposition (Prometheus scrapes this every 15s in the `obs` profile)
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx

from .exposition import CONTENT_TYPE, render
from .service import collect

log = logging.getLogger("console.metrics_export")

router = APIRouter()


@router.get("/prometheus", response_class=PlainTextResponse)
async def prometheus(ctx: Ctx = Depends(get_ctx)) -> PlainTextResponse:
    try:
        families = await collect(ctx)
    except Exception as e:
        log.exception("metrics scrape failed")
        raise HTTPException(503, "metrics unavailable") from e
    return PlainTextResponse(render(families), media_type=CONTENT_TYPE)
