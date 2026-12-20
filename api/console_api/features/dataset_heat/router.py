"""HTTP API for dataset_heat, mounted at /api/v1/dataset_heat.

GET  /overview                      counts and storage per rating, schema heat grid, top hot
GET  /datasets                      filtered, sorted, paged list (rating, schema, catalog, kind, origin, owner, q,
                                    min_idle_days, sort, order, limit, offset)
GET  /datasets/{fqn}                one object: series, top users/tools, dependents, blockers, action history
GET  /cleanup                       cleanup candidates with safety check, reclaim and cost
POST /actions                       deprecate | undeprecate | keep | notify | schedule_drop (admin)
GET  /config, PUT /config (admin)   rating thresholds and cleanup policy
POST /recompute (admin)             purge system/metadata objects from stored rollups and inventory
POST /refresh (admin)               roll up pending events and refresh the inventory now
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin, require_admin

from . import config as cfgmod
from . import exclusion, service, worker

router = APIRouter(tags=["dataset_heat"])


async def _load(ctx: Ctx) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    cfg = await cfgmod.load(ctx.db)
    rows, meta = await service.build_rows(ctx, cfg)
    return rows, meta, cfg


@router.get("/overview")
async def get_overview(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows, meta, _ = await _load(ctx)
    return service.overview(rows, meta)


@router.get("/datasets")
@router.get("/datasets/", include_in_schema=False)
async def list_datasets(
    rating: str | None = None, schema: str | None = None, catalog: str | None = None, kind: str | None = None,
    origin: str | None = None, owner: str | None = None, q: str | None = None,
    min_idle_days: float | None = Query(None, ge=0),
    sort: str = Query("reads_30d"), order: Literal["asc", "desc"] = "desc",
    limit: int = Query(200, ge=1, le=5000), offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    rows, meta, _ = await _load(ctx)
    hits = service.filter_rows(rows, meta, rating=rating, schema=schema, catalog=catalog, kind=kind, origin=origin,
                               owner=owner, q=q, min_idle_days=min_idle_days)
    hits = service.sort_rows(hits, sort, order)
    return {"items": hits[offset:offset + limit], "total": len(hits), "history_days": meta["history_days"]}


@router.get("/datasets/{fqn:path}")
async def get_dataset(fqn: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows, meta, cfg = await _load(ctx)
    d = await service.detail(ctx, fqn.lower(), rows, meta, cfg)
    if d is None:
        raise HTTPException(404, f"unknown object {fqn!r}")
    return d


@router.get("/cleanup")
@router.get("/cleanup/", include_in_schema=False)
async def get_cleanup(
    idle_days: float | None = Query(None, ge=1), min_bytes: int = Query(0, ge=0), safe_only: bool = False,
    sort: Literal["safe", "bytes", "idle", "cost", "name"] = "safe", q: str | None = None,
    schema: str | None = None, limit: int = Query(500, ge=1, le=5000), ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    rows, meta, cfg = await _load(ctx)
    return await service.candidates(ctx, rows, meta, cfg, idle_days=idle_days, min_bytes=min_bytes,
                                    safe_only=safe_only, sort=sort, limit=limit, q=q, schema=schema)


class ActionBody(BaseModel):
    action: Literal["deprecate", "undeprecate", "keep", "notify", "schedule_drop"]
    fqns: list[str] = Field(min_length=1, max_length=500)
    note: str | None = None
    planned_for: date | None = None
    force: bool = False


@router.post("/actions")
async def post_action(body: ActionBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
                      ) -> dict[str, Any]:
    if body.action == "schedule_drop" and not is_admin(user):
        raise HTTPException(403, "scheduling a drop is admin only")
    if body.force and not is_admin(user):
        raise HTTPException(403, "force is admin only")
    if body.action == "schedule_drop" and body.planned_for is None:
        raise HTTPException(422, "planned_for is required for schedule_drop")
    rows, meta, cfg = await _load(ctx)
    try:
        return await service.act(ctx, body.action, [f.lower() for f in body.fqns], str(user), rows=rows, meta=meta,
                                 cfg=cfg, note=body.note, planned_for=body.planned_for, force=body.force)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/config")
async def get_config(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"config": await cfgmod.load(ctx.db), "defaults": cfgmod.DEFAULTS}


@router.put("/config")
async def put_config(patch: dict[str, Any], ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)
                     ) -> dict[str, Any]:
    try:
        return {"config": await cfgmod.save(ctx.db, patch, str(admin)), "defaults": cfgmod.DEFAULTS}
    except cfgmod.ConfigError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/refresh")
async def refresh(ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)) -> dict[str, Any]:
    consumed = await worker.consume(ctx)
    inv = await worker.refresh_inventory(ctx)
    return {"events_rolled_up": consumed, "inventory": inv}


@router.post("/recompute")
async def recompute(ctx: Ctx = Depends(get_ctx), admin: str = Depends(require_admin)) -> dict[str, Any]:
    """Rebuild the stored rollups and inventory without system, metadata and console-internal objects."""
    return await exclusion.purge(ctx.db)
