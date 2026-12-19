"""/api/v1/freshness"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .feeders import scan_once
from .service import FreshnessService

router = APIRouter()


def _svc(ctx: Ctx) -> FreshnessService:
    return ctx.registry.service("freshness") or FreshnessService(ctx)


class SettingsBody(BaseModel):
    stamp_comments: bool | None = None
    stamp_schemas: list[str] | None = None


async def _list(
    catalog: str | None = None,
    schema: str | None = None,
    stale_minutes: float | None = None,
    include_dropped: bool = False,
    include_internal: bool = False,
    q: str | None = None,
    sort: Literal["name", "overdue"] = "name",
    team: str | None = None,
    owner: str | None = None,
    limit: int | None = Query(None, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await _svc(ctx).list_page(
        stale_minutes=stale_minutes,
        catalog=catalog,
        schema=schema,
        include_dropped=include_dropped,
        include_internal=include_internal,
        q=q,
        sort=sort,
        team=team,
        owner=owner,
        limit=limit,
        offset=offset,
    )


router.add_api_route("", _list, methods=["GET"])
router.add_api_route("/", _list, methods=["GET"], include_in_schema=False)


@router.get("/teams")
async def teams(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"items": await _svc(ctx).teams()}


@router.post("/refresh", dependencies=[Depends(require_admin)])
async def refresh(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await scan_once(ctx, _svc(ctx))


@router.get("/settings", dependencies=[Depends(require_admin)])
async def get_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _svc(ctx).get_settings()


@router.put("/settings", dependencies=[Depends(require_admin)])
async def put_settings(body: SettingsBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    patch = body.model_dump(exclude_none=True)
    if "stamp_schemas" in patch:
        patch["stamp_schemas"] = [s.strip().lower() for s in patch["stamp_schemas"] if s.strip()]
    return await _svc(ctx).put_settings(patch)


@router.get("/{catalog}/{schema}/{table}")
async def get_one(catalog: str, schema: str, table: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await _svc(ctx).list(None, catalog, schema, True, True)
    for r in rows:
        if r["table"] == table.lower():
            return r
    raise HTTPException(404, f"no freshness record for {catalog}.{schema}.{table}")
