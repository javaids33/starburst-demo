"""/api/v1/chargeback"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import User, get_ctx, require_admin
from console_api.core.timeparse import parse_since
from console_api.features.cost_model.calc import cluster_cost, pick_pricing  # pure formulas, single implementation

from .report import GROUP_BYS, IDLE_KEY, aggregate, build_report, current_period, period_bounds, split_internal, to_csv
from .store import resolve_events

router = APIRouter()


class SettingsBody(BaseModel):
    allocate_idle: bool


def _bounds(period: str | None) -> tuple[str, datetime, datetime]:
    period = period or current_period()
    try:
        start, end = period_bounds(period)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return period, start, end


async def _allocate_idle(ctx: Ctx) -> bool:
    return bool(await ctx.db.fetchval("SELECT allocate_idle FROM chargeback_settings WHERE id = 1"))


async def _budgets(ctx: Ctx) -> dict[str, float]:
    svc = ctx.registry.service("teams")
    if svc is None:
        return {}
    out: dict[str, float] = {}
    for t in await svc.list_teams():
        if t.get("monthly_budget_usd") is not None:
            out[t["name"]] = float(t["monthly_budget_usd"])
    return out


async def _cluster(ctx: Ctx, start: datetime, end: datetime) -> float:
    now = datetime.now(UTC)
    hours = max(0.0, (min(end, now) - start).total_seconds() / 3600)
    rows = await ctx.db.fetch("SELECT * FROM cost_model_pricing ORDER BY effective_from, id")
    return cluster_cost(pick_pricing(rows, now), hours)


async def make_report(
    ctx: Ctx, period: str, group_by: str, allocate_idle: bool | None = None, hide_internal: bool = False
) -> dict[str, Any]:
    """hide_internal drops platform/acceptance/accept_* teams and their cost, so idle is unchanged."""
    period, start, end = _bounds(period)
    if group_by not in GROUP_BYS:
        raise HTTPException(422, f"group_by must be one of {', '.join(GROUP_BYS)}")
    if allocate_idle is None:
        allocate_idle = await _allocate_idle(ctx)
    agg = await aggregate(ctx.db, start, end, group_by)
    cluster = await _cluster(ctx, start, end)
    hidden: dict[str, Any] = {"teams": [], "cost_usd": 0.0, "queries": 0}
    if hide_internal:
        agg, hidden = split_internal(agg)
        cluster = max(0.0, cluster - hidden["cost_usd"])
    rep = build_report(
        agg,
        cluster=cluster,
        allocate_idle=allocate_idle,
        budgets=await _budgets(ctx),
        group_by=group_by,
    )
    rep["period"] = period
    rep["hide_internal"] = hide_internal
    rep["hidden"] = hidden
    return rep


@router.get("")
@router.get("/")
async def root() -> dict[str, Any]:
    return {"feature": "chargeback", "idle_key": IDLE_KEY}


@router.get("/report")
async def report(
    period: str | None = None,
    group_by: str = "team",
    allocate_idle: bool | None = None,
    hide_internal: bool = True,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await make_report(ctx, period or current_period(), group_by, allocate_idle, hide_internal)


@router.get("/report.csv")
async def report_csv(
    period: str | None = None,
    group_by: str = "team",
    allocate_idle: bool | None = None,
    hide_internal: bool = True,
    ctx: Ctx = Depends(get_ctx),
) -> Response:
    rep = await make_report(ctx, period or current_period(), group_by, allocate_idle, hide_internal)
    return Response(
        to_csv(rep),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="chargeback-{rep["period"]}.csv"'},
    )


@router.get("/settings")
async def get_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"allocate_idle": await _allocate_idle(ctx)}


@router.put("/settings")
async def put_settings(
    body: SettingsBody, ctx: Ctx = Depends(get_ctx), _admin: User = Depends(require_admin)
) -> dict[str, Any]:
    await ctx.db.execute(
        "INSERT INTO chargeback_settings (id, allocate_idle) VALUES (1, %s) "
        "ON CONFLICT (id) DO UPDATE SET allocate_idle = EXCLUDED.allocate_idle",
        body.allocate_idle,
    )
    return {"allocate_idle": body.allocate_idle}


class SnapshotBody(BaseModel):
    period: str | None = None


@router.post("/snapshots")
async def create_snapshot(body: SnapshotBody | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    period, start, end = _bounds(body.period if body else None)
    rep = await make_report(ctx, period, "team")
    pricing_ids = await ctx.db.fetchval(
        "SELECT coalesce(array_agg(DISTINCT pricing_id) FILTER (WHERE pricing_id IS NOT NULL), '{}') "
        "FROM cost_model_query WHERE end_time >= %s AND end_time < %s",
        start, end,
    )  # fmt: skip
    rep["budgets"] = await _budgets(ctx)
    row = await ctx.db.fetchrow(
        "INSERT INTO chargeback_snapshots (period, pricing_ids, payload) VALUES (%s, %s, %s::jsonb) "
        "RETURNING id, period, generated_at, pricing_ids, payload",
        period, list(pricing_ids or []), json.dumps(rep, default=str),
    )  # fmt: skip
    return row or {}


@router.get("/snapshots")
async def list_snapshots(period: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    where, args = ("WHERE period = %s", [period]) if period else ("", [])
    rows = await ctx.db.fetch(
        f"SELECT id, period, generated_at, pricing_ids FROM chargeback_snapshots {where} "
        "ORDER BY generated_at DESC, id DESC",
        *args,
    )
    return {"items": rows, "total": len(rows)}


@router.get("/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "SELECT id, period, generated_at, pricing_ids, payload FROM chargeback_snapshots WHERE id = %s", snapshot_id
    )
    if not row:
        raise HTTPException(404, "snapshot not found")
    return row


@router.get("/teams/{team}/drill")
async def team_drill(team: str, period: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    period, start, end = _bounds(period)
    out: dict[str, Any] = {"team": team, "period": period}
    for gb in ("team,user", "team,workload_type", "team,catalog"):
        agg = await aggregate(ctx.db, start, end, gb, team=team)
        out["by_" + gb.split(",")[1]] = [
            {
                "key": r["sub"], "queries": int(r["queries"] or 0), "cpu_s": float(r["cpu_s"] or 0),
                "scan_bytes": float(r["scan_bytes"] or 0), "cost_usd": float(r["cost_usd"] or 0),
            }
            for r in agg
        ]  # fmt: skip
    out["daily"] = await ctx.db.fetch(
        "SELECT day, queries, cpu_s, scan_bytes, cost_usd FROM chargeback_team_daily "
        "WHERE team = %s AND day >= %s AND day < %s ORDER BY day",
        team, start.date(), end.date(),
    )  # fmt: skip
    out["top_queries"] = await ctx.db.fetch(
        "SELECT c.query_id, c.end_time, c.user_name, c.cost_total_usd, left(e.sql, 2000) AS sql "
        "FROM cost_model_query c LEFT JOIN chargeback_query_team t ON t.query_id = c.query_id "
        "LEFT JOIN query_events e ON e.query_id = c.query_id "
        "WHERE coalesce(t.team, 'Unassigned') = %s AND c.end_time >= %s AND c.end_time < %s "
        "ORDER BY c.cost_total_usd DESC, c.query_id LIMIT 10",
        team, start, end,
    )  # fmt: skip
    budget = (await _budgets(ctx)).get(team)
    cost = sum(r["cost_usd"] for r in out["by_user"])
    out["cost_usd"] = cost
    out["budget"] = budget
    out["budget_used_pct"] = cost / budget * 100 if budget else None
    return out


@router.post("/reresolve")
async def reresolve(
    since: str = "30d", ctx: Ctx = Depends(get_ctx), _admin: User = Depends(require_admin)
) -> dict[str, Any]:
    """Re-resolve the team of every completed, non-internal query since `since`. Idempotent."""
    try:
        start = parse_since(since)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    last_id, n = 0, 0
    while True:
        evs = await ctx.db.fetch(
            "SELECT * FROM query_events_completed WHERE NOT internal AND end_time >= %s AND id > %s "
            "ORDER BY id LIMIT 1000",
            start, last_id,
        )  # fmt: skip
        if not evs:
            break
        n += await resolve_events(ctx, evs)
        last_id = max(int(e["id"]) for e in evs)
    return {"reresolved": n, "since": start.isoformat()}
