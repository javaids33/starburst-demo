"""HTTP API: /api/v1/anomalies."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin
from console_api.core.timeparse import parse_since

from .worker import load_settings

router = APIRouter()

Direction = Literal["slower", "faster"]
Cause = Literal["queueing", "plan_change", "data_growth", "planning_slow", "connector_latency", "unknown"]

RUN_HISTORY_SQL = (
    "SELECT query_id, end_time, state, user_name, wall_s, queued_s, planning_s, cpu_s, physical_input_bytes, "
    "plan_hash, resource_group FROM query_events_completed "
    "WHERE fingerprint = %s AND NOT internal ORDER BY completed_seq DESC LIMIT 50"
)


class SettingsIn(BaseModel):
    z: float = Field(default=3.5, gt=0, le=100)
    min_runs: int = Field(default=10, ge=3, le=1000)
    min_wall_s: float = Field(default=2.0, ge=0, le=86400)


async def _list(
    since: str = "7d",
    user: str | None = None,
    direction: Direction | None = None,
    cause: Cause | None = None,
    status: Literal["open", "all"] = "open",
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        t0 = parse_since(since)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    where, args = ["detected_at >= %s"], [t0]
    if status == "open":
        where.append("acknowledged_at IS NULL")
    for col, val in (("user_name", user), ("direction", direction), ("cause", cause)):
        if val:
            where.append(f"{col} = %s")
            args.append(val)
    w = " AND ".join(where)
    items = await ctx.db.fetch(
        f"SELECT * FROM anomalies_anomalies WHERE {w} ORDER BY detected_at DESC, id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    total = await ctx.db.fetchval(f"SELECT count(*) FROM anomalies_anomalies WHERE {w}", *args)
    return {"items": items, "total": int(total or 0)}


router.add_api_route("", _list, methods=["GET"])
router.add_api_route("/", _list, methods=["GET"], include_in_schema=False)


@router.get("/settings")
async def get_settings_(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await load_settings(ctx.db)


@router.put("/settings", dependencies=[Depends(require_admin)])
async def put_settings(body: SettingsIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    await ctx.db.execute(
        "INSERT INTO anomalies_settings (id, z, min_runs, min_wall_s) VALUES (1, %s, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET z = EXCLUDED.z, min_runs = EXCLUDED.min_runs, min_wall_s = EXCLUDED.min_wall_s",
        body.z, body.min_runs, body.min_wall_s,
    )
    return await load_settings(ctx.db)


@router.get("/baselines/{fingerprint}")
async def baseline(fingerprint: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM anomalies_baselines WHERE fingerprint = %s", fingerprint)
    if row is None:
        raise HTTPException(404, "no baseline for this fingerprint")
    return row


@router.post("/{anomaly_id}/ack")
async def ack(anomaly_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "UPDATE anomalies_anomalies SET acknowledged_by = COALESCE(acknowledged_by, %s), "
        "acknowledged_at = COALESCE(acknowledged_at, now()) WHERE id = %s RETURNING *",
        str(user), anomaly_id,
    )
    if row is None:
        raise HTTPException(404, "anomaly not found")
    return row


@router.get("/{query_id}")
async def detail(query_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    a = await ctx.db.fetchrow("SELECT * FROM anomalies_anomalies WHERE query_id = %s", query_id)
    if a is None:
        raise HTTPException(404, "no anomaly for this query")
    base = await ctx.db.fetchrow("SELECT * FROM anomalies_baselines WHERE fingerprint = %s", a["fingerprint"])
    runs = await ctx.db.fetch(RUN_HISTORY_SQL, a["fingerprint"])
    return {"anomaly": a, "baseline": base, "runs": list(reversed(runs))}
