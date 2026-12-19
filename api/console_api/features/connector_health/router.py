"""HTTP API, mounted at /api/v1/connector_health.

GET  /catalogs?minutes=60                      one card per catalog: latest probe + window error rate
GET  /catalogs/{name}/series?minutes=60        per-minute counts and error rate (gaps filled with zeros)
POST /catalogs/{name}/probe                    run the probe now and store the result
GET  /direct?minutes=1440&top=5&explain=true  direct (JDBC) catalogs: rows/bytes pulled, pushdown, load by team/tool
GET  /direct/{name}                            one catalog, same shape (items[0] only)
PUT  /catalogs/{name}/optout                   admin only; body {"opted_out": bool} excludes from auto probes
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import User, current_user, get_ctx, require_admin

from . import direct, service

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


@router.get("/direct")
async def direct_overview(
    minutes: int = Query(1440, ge=5, le=service.MAX_WINDOW_MIN * 7),
    top: int = Query(direct.DEFAULT_TOP, ge=1, le=direct.MAX_TOP),
    explain: bool = True,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    return await direct.overview(ctx, minutes, top, explain=explain)


@router.get("/direct/{name}")
async def direct_catalog(
    name: str,
    minutes: int = Query(1440, ge=5, le=service.MAX_WINDOW_MIN * 7),
    top: int = Query(direct.DEFAULT_TOP, ge=1, le=direct.MAX_TOP),
    explain: bool = True,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    res = await direct.overview(ctx, minutes, top, explain=explain, only=_name(name))
    if not res["items"]:
        raise HTTPException(404, f"{name} is not a direct (JDBC) catalog")
    return {**res["items"][0], "window_minutes": minutes}
