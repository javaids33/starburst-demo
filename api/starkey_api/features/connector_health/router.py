"""HTTP API, mounted at /api/v1/connector_health.

GET  /catalogs?minutes=60                      one card per catalog: latest probe + window error rate
GET  /catalogs/{name}/series?minutes=60        per-minute counts and error rate (gaps filled with zeros)
POST /catalogs/{name}/probe                    run the probe now and store the result
PUT  /catalogs/{name}/optout                   admin only; body {"opted_out": bool} excludes from auto probes
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from starkey_api.core.context import Ctx
from starkey_api.core.deps import User, current_user, get_ctx, require_admin

from . import service

router = APIRouter()


class OptOutBody(BaseModel):
    opted_out: bool


def _name(raw: str) -> str:
    try:
        return service.normalize_catalog(raw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/catalogs")
async def list_catalogs(
    minutes: int = Query(service.DEFAULT_WINDOW_MIN, ge=1, le=service.MAX_WINDOW_MIN),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    return await service.catalog_overview(ctx.db, minutes)


@router.get("/catalogs/{name}/series")
async def catalog_series(
    name: str,
    minutes: int = Query(service.DEFAULT_WINDOW_MIN, ge=1, le=service.MAX_WINDOW_MIN),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    return await service.series(ctx.db, _name(name), minutes)


@router.post("/catalogs/{name}/probe")
async def probe_now(name: str, ctx: Ctx = Depends(get_ctx), user: User = Depends(current_user)) -> dict[str, Any]:
    return await service.probe_catalog(ctx, _name(name))


@router.put("/catalogs/{name}/optout")
async def set_optout(
    name: str,
    body: OptOutBody,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(require_admin),
) -> dict[str, Any]:
    catalog = _name(name)
    await service.set_optout(ctx.db, catalog, body.opted_out, str(user))
    return {"catalog": catalog, "opted_out": body.opted_out}
