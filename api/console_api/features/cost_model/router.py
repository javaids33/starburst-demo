"""/api/v1/cost_model"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import User, get_ctx, require_admin
from console_api.core.timeparse import parse_since

from .calc import cluster_cost, compute_cost, pick_pricing
from .service import CostService
from .store import EVENT_COLS, load_pricing, upsert_events

router = APIRouter()

GROUPS = {
    "user": "coalesce(q.user_name, 'unknown')",
    "day": "to_char(date_trunc('day', q.end_time AT TIME ZONE 'UTC'), 'YYYY-MM-DD')",
    "fingerprint": "coalesce(q.fingerprint, 'unknown')",
    "source": "coalesce(q.source, 'unknown')",
    "catalog": "coalesce(q.catalogs[1], 'unknown')",
    "resource_group": "coalesce(q.resource_group, 'unknown')",
    "workload_type": "coalesce(w.workload_type, 'unknown')",
}
TOP_ORDER = {
    "cost": "q.cost_total_usd",
    "cpu": "e.cpu_s",
    "wall": "e.wall_s",
    "scan": "e.physical_input_bytes",
}


def _since(value: str) -> datetime:
    try:
        return parse_since(value)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


class PricingBody(BaseModel):
    effective_from: datetime | None = None
    model: Literal["vcpu_hour", "node_hour"] = "vcpu_hour"
    vcpu_hour_usd: float = Field(0.04, ge=0)
    node_hour_usd: float = Field(0.40, ge=0)
    vcpus_per_node: int = Field(8, gt=0)
    mem_gb_hour_usd: float = Field(0.005, ge=0)
    scan_tb_usd: float = Field(5.0, ge=0)
    cluster_nodes: int = Field(1, ge=0)
    currency: str = Field("USD", min_length=1, max_length=8)


@router.get("")
async def root() -> dict[str, Any]:
    return {"feature": "cost_model", "model": "allocation"}


@router.get("/pricing")
async def get_pricing(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await load_pricing(ctx.db)
    now = datetime.now(UTC)
    return {"items": rows, "total": len(rows), "current": pick_pricing(rows, now)}


@router.put("/pricing")
async def put_pricing(
    body: PricingBody, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)
) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "INSERT INTO cost_model_pricing (effective_from, model, vcpu_hour_usd, node_hour_usd, vcpus_per_node, "
        "mem_gb_hour_usd, scan_tb_usd, cluster_nodes, currency, created_by) "
        "VALUES (coalesce(%s, now()), %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        body.effective_from, body.model, body.vcpu_hour_usd, body.node_hour_usd, body.vcpus_per_node,
        body.mem_gb_hour_usd, body.scan_tb_usd, body.cluster_nodes, body.currency, str(user),
    )  # fmt: skip
    return row or {}


@router.get("/queries/top")
async def top_queries(
    by: Literal["cost", "cpu", "wall", "scan"] = "cost",
    since: str = "7d",
    user: str | None = None,
    limit: int = Query(20, ge=1, le=500),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    args: list[Any] = [_since(since)]
    where = "q.end_time >= %s"
    if user:
        where += " AND q.user_name = %s"
        args.append(user)
    args.append(limit)
    rows = await ctx.db.fetch(
        "SELECT q.query_id, q.end_time, q.user_name, q.source, q.fingerprint, q.catalogs, q.resource_group, "
        "q.cost_cpu_usd, q.cost_mem_usd, q.cost_scan_usd, q.cost_total_usd, "
        "e.cpu_s, e.wall_s, e.physical_input_bytes, e.state, left(e.sql, 4000) AS sql "
        "FROM cost_model_query q LEFT JOIN query_events e ON e.query_id = q.query_id "
        f"WHERE {where} ORDER BY {TOP_ORDER[by]} DESC NULLS LAST, q.query_id LIMIT %s",
        *args,
    )
    return {"items": rows, "total": len(rows), "by": by}


@router.get("/queries/{query_id}")
async def query_cost(query_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await CostService(ctx).cost_for(query_id)
    if row is None:
        raise HTTPException(404, "no cost for this query")
    return row


@router.get("/summary")
async def summary(
    since: str = "7d",
    group_by: Literal["user", "day", "fingerprint", "source", "catalog", "resource_group", "workload_type"] = "user",
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    start = _since(since)
    now = datetime.now(UTC)
    join = ""
    if group_by == "workload_type":
        if await ctx.db.fetchval("SELECT to_regclass('workload_classifier_v') IS NOT NULL"):
            join = "LEFT JOIN workload_classifier_v w ON w.query_id = q.query_id"
        else:
            join = "LEFT JOIN (SELECT NULL::text AS query_id, NULL::text AS workload_type) w ON false"
    key = GROUPS[group_by]
    rows = await ctx.db.fetch(
        f"SELECT {key} AS key, count(*)::bigint AS queries, "
        "coalesce(sum(q.cost_total_usd), 0) AS cost_total_usd, coalesce(sum(q.cost_cpu_usd), 0) AS cost_cpu_usd, "
        "coalesce(sum(q.cost_mem_usd), 0) AS cost_mem_usd, coalesce(sum(q.cost_scan_usd), 0) AS cost_scan_usd "
        f"FROM cost_model_query q {join} WHERE q.end_time >= %s GROUP BY 1 "
        "ORDER BY 3 DESC, 1",
        start,
    )
    if group_by == "day":
        rows.sort(key=lambda r: str(r["key"]))
    allocated = sum(float(r["cost_total_usd"] or 0) for r in rows)
    queries = sum(int(r["queries"] or 0) for r in rows)
    hours = (now - start).total_seconds() / 3600
    cluster = cluster_cost(pick_pricing(await load_pricing(ctx.db), now), hours)
    return {
        "rows": rows,
        "allocated": allocated,
        "cluster_cost": cluster,
        "unallocated": max(0.0, cluster - allocated),
        "queries": queries,
        "avg_cost": allocated / queries if queries else 0.0,
        "since": start.isoformat(),
        "hours": hours,
        "group_by": group_by,
    }


@router.get("/internal")
async def internal_spend(since: str = "7d", ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Spend of Trino Console's own (internal) queries, computed on the fly and never part of allocated cost."""
    start = _since(since)
    events = await ctx.db.fetch(
        f"SELECT {EVENT_COLS} FROM query_events WHERE internal AND end_time >= %s AND end_time IS NOT NULL", start
    )
    pricing = await load_pricing(ctx.db)
    total = 0.0
    for ev in events:
        p = pick_pricing(pricing, ev["end_time"])
        if p:
            total += compute_cost(ev, p)["cost_total_usd"]
    return {"queries": len(events), "cost_total_usd": total, "since": start.isoformat()}


@router.post("/recompute")
async def recompute(
    since: str = "30d", ctx: Ctx = Depends(get_ctx), _admin: User = Depends(require_admin)
) -> dict[str, Any]:
    """Recompute stored costs for completed, non-internal queries since `since`. Idempotent."""
    start = _since(since)
    pricing = await load_pricing(ctx.db)
    last_id, n = 0, 0
    while True:
        evs = await ctx.db.fetch(
            f"SELECT id, {EVENT_COLS} FROM query_events_completed WHERE NOT internal AND end_time >= %s "
            "AND id > %s ORDER BY id LIMIT 1000",
            start, last_id,
        )  # fmt: skip
        if not evs:
            break
        n += await upsert_events(ctx.db, evs, pricing)
        last_id = max(int(e["id"]) for e in evs)
    return {"recomputed": n, "since": start.isoformat()}
