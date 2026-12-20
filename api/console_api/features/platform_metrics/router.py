# ruff: noqa: E501
"""HTTP API for platform_metrics, mounted at /api/v1/platform_metrics.

GET  /catalog                         tabs and every metric's definition and data source
GET  /query-plane?days=7&dim=user     failure rate, queue wait, plan vs exec, cost, scan efficiency, writes, heat, views,
                                      repeated queries, client adoption, memory   (dim: user | team | group)
GET  /capacity?days=7                 CPU, node churn, heap headroom, autoscale lag, resource groups, concurrency heat map
GET  /governance?days=30              access denied, grant churn, worksheets, job reliability, platform jobs
GET  /cross-plane?days=7&retry_minutes=30   cost per group by hour, denied-then-retried, queue/failures over load
GET  /status                          rollup freshness, history coverage, seeded (simulated) hours
POST /refresh (admin)                 roll up pending events and samples now
POST /recompute (admin)               rebuild every event-derived rollup from scratch (test users, test objects and
                                      internal events excluded); run it after cleanup_test_data.py
POST /capacity/backfill (admin)       write simulated capacity history  {days, seed}
DELETE /capacity/backfill (admin)     remove every simulated row
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from console_api.core import watermark
from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from . import capacity, catalog, cplane, gplane, qplane, recompute, worker, xplane
from .common import iso

router = APIRouter(tags=["platform_metrics"])


class BackfillBody(BaseModel):
    days: int = Field(30, ge=1, le=90)
    seed: int = 7


@router.get("/catalog")
async def get_catalog() -> dict[str, Any]:
    return {"tabs": catalog.TABS, "metrics": [catalog.info(m) | {"tab": catalog.METRICS[m]["tab"]} for m in catalog.METRICS]}


@router.get("/query-plane")
async def query_plane(days: float = Query(7, gt=0, le=400), dim: str = Query("user", pattern="^(user|team|group)$"),
                      ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await qplane.query_plane(ctx, days, dim)


@router.get("/capacity")
async def capacity_plane(days: float = Query(7, gt=0, le=400), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await cplane.capacity_plane(ctx, days)


@router.get("/governance")
async def governance(days: float = Query(30, gt=0, le=400), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await gplane.governance(ctx, days)


@router.get("/cross-plane")
async def cross_plane(days: float = Query(7, gt=0, le=400), retry_minutes: int = Query(30, ge=1, le=1440),
                      ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await xplane.cross_plane(ctx, days, retry_minutes)


@router.get("/status")
async def status(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    db = ctx.db
    cap = await db.fetchrow("SELECT count(*) AS hours, count(*) FILTER (WHERE simulated) AS seeded, min(hour) AS first, max(hour) AS last "
                            "FROM platform_metrics_capacity") or {}
    ev = await db.fetchrow("SELECT count(*) AS hours, min(hour) AS first, max(hour) AS last, COALESCE(sum(queries), 0) AS queries "
                           "FROM (SELECT hour, sum(queries) AS queries FROM platform_metrics_hourly GROUP BY 1) h") or {}
    pending = await db.fetchval("SELECT count(*) FROM query_events_completed WHERE NOT internal AND completed_seq > %s",
                                await watermark.get(ctx, worker.CONSUMER))
    return {"events": {"hours": int(ev.get("hours") or 0), "first": iso(ev.get("first")), "last": iso(ev.get("last")),
                       "queries": int(ev.get("queries") or 0), "pending": int(pending or 0)},
            "capacity": {"hours": int(cap.get("hours") or 0), "seeded_hours": int(cap.get("seeded") or 0),
                         "live_hours": int(cap.get("hours") or 0) - int(cap.get("seeded") or 0), "first": iso(cap.get("first")), "last": iso(cap.get("last"))}}


@router.post("/refresh", dependencies=[Depends(require_admin)])
async def refresh(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await worker.refresh_all(ctx, full_cost=True)


@router.post("/recompute", dependencies=[Depends(require_admin)])
async def recompute_rollups(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await recompute.recompute(ctx)


@router.post("/capacity/backfill", dependencies=[Depends(require_admin)])
async def backfill(body: BackfillBody | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    b = body or BackfillBody()
    return await capacity.backfill(ctx, b.days, b.seed)


@router.delete("/capacity/backfill", dependencies=[Depends(require_admin)])
async def clear_backfill(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"deleted": await capacity.clear_simulated(ctx.db)}
