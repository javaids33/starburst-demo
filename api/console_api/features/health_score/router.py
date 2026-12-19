"""/api/v1/health_score"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .service import HealthScoreService, SettingsError

router = APIRouter()


def _svc(ctx: Ctx) -> HealthScoreService:
    return ctx.registry.service("health_score") or HealthScoreService(ctx)


class WeightsBody(BaseModel):
    freshness: float | None = None
    quality: float | None = None
    reliability: float | None = None


@router.get("/tables/{fqn}/history")
async def table_history(fqn: str, days: int = 30, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await _svc(ctx).history(fqn, max(1, min(days, 90)))
    return {"items": rows, "total": len(rows)}


@router.get("/tables/{fqn}")
async def table_score(fqn: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    r = await _svc(ctx).get(fqn)
    if r is None:
        raise HTTPException(404, "no health score for this table")
    return r


@router.get("/products/{product_id}")
async def product_score(product_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    r = await _svc(ctx).product(product_id)
    if r is None:
        raise HTTPException(404, "no such data product")
    return r


async def _leaderboard(
    worst: bool = False, limit: int = 50, q: str | None = None, ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    rows = await _svc(ctx).leaderboard(worst, max(1, min(limit, 500)), q)
    return {"items": rows, "total": len(rows)}


async def _get_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"weights": await _svc(ctx).get_weights()}


async def _put_settings(body: WeightsBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    try:
        return {"weights": await _svc(ctx).set_weights(body.model_dump(exclude_none=True))}
    except SettingsError as e:
        raise HTTPException(422, str(e)) from e


for _p in ("/leaderboard", "/leaderboard/"):
    router.add_api_route(_p, _leaderboard, methods=["GET"], include_in_schema=_p == "/leaderboard")
for _p in ("/settings", "/settings/"):
    router.add_api_route(_p, _get_settings, methods=["GET"], include_in_schema=_p == "/settings")
    router.add_api_route(
        _p, _put_settings, methods=["PUT"], dependencies=[Depends(require_admin)], include_in_schema=_p == "/settings"
    )
