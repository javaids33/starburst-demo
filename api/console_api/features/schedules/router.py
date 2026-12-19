"""/api/v1/schedules routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin

from . import cronutil, service

router = APIRouter()

FIRE_STATES = ("fired", "skipped", "succeeded", "failed", "cancelled")


class ScheduleIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    target_type: str = Field(min_length=1, max_length=40)
    target_id: str = Field(min_length=1, max_length=300)
    target_name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    cron: str
    timezone: str = "UTC"
    enabled: bool = True
    misfire_policy: Literal["skip", "run_once"] = "skip"
    max_concurrent: int = Field(default=1, ge=1, le=100)
    failure_limit: int = Field(default=5, ge=0, le=1000)


class SchedulePatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    target_type: str | None = None
    target_id: str | None = None
    target_name: str | None = None
    params: dict[str, Any] | None = None
    cron: str | None = None
    timezone: str | None = None
    enabled: bool | None = None
    misfire_policy: Literal["skip", "run_once"] | None = None
    max_concurrent: int | None = Field(default=None, ge=1, le=100)
    failure_limit: int | None = Field(default=None, ge=0, le=1000)


def _unprocessable(e: Exception) -> HTTPException:
    if isinstance(e, service.DuplicateName):
        return HTTPException(409, str(e))
    return HTTPException(422, str(e))


async def _get_or_404(ctx: Ctx, sid: UUID) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM schedules_schedules WHERE id = %s", sid)
    if row is None:
        raise HTTPException(404, "schedule not found")
    return row


def _check_edit(ctx: Ctx, user: Any, row: dict[str, Any]) -> None:
    if not (is_admin(user, ctx.settings) or (row.get("owner") and row["owner"] == str(user))):
        raise HTTPException(403, "only the owner or an admin can change this schedule")


async def _list(
    ctx: Ctx, target_type: str | None, target_id: str | None, enabled: bool | None, limit: int, offset: int
) -> dict[str, Any]:
    where, args = [], []
    if target_type:
        where.append("target_type = %s")
        args.append(target_type)
    if target_id:
        where.append("target_id = %s")
        args.append(target_id)
    if enabled is not None:
        where.append("enabled = %s")
        args.append(enabled)
    w = f" WHERE {' AND '.join(where)}" if where else ""
    total = await ctx.db.fetchval(f"SELECT count(*) FROM schedules_schedules{w}", *args)
    items = await ctx.db.fetch(
        "SELECT s.id, s.name, s.target_type, s.target_id, s.target_name, s.params, s.cron, s.timezone, s.enabled, "
        "s.misfire_policy, s.max_concurrent, s.failure_limit, s.consecutive_failures, s.next_run_at, s.last_run_at, "
        "s.owner, s.created_at, "
        "COALESCE(s.est_duration_s, (SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY h.duration_s))::int "
        "FROM (SELECT f.duration_s FROM schedules_fires f WHERE f.schedule_id = s.id AND f.duration_s IS NOT NULL "
        "AND f.state IN ('succeeded', 'failed') ORDER BY f.fired_at DESC LIMIT 10) h)) AS est_duration_s, "
        "(SELECT f.state FROM schedules_fires f WHERE f.schedule_id = s.id "
        "ORDER BY f.fired_at DESC LIMIT 1) AS last_state "
        f"FROM (SELECT * FROM schedules_schedules{w}) s ORDER BY s.name LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": items, "total": int(total or 0)}


@router.get("")
async def root_list(
    target_type: str | None = None,
    target_id: str | None = None,
    enabled: bool | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await _list(ctx, target_type, target_id, enabled, limit, offset)


@router.get("/schedules")
async def list_schedules(
    target_type: str | None = None,
    target_id: str | None = None,
    enabled: bool | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await _list(ctx, target_type, target_id, enabled, limit, offset)


@router.post("/schedules", status_code=201)
async def create_schedule(body: ScheduleIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Any:
    try:
        return await service.create_schedule(ctx, body.model_dump(), owner=str(user))
    except service.ScheduleError as e:
        raise _unprocessable(e) from e


@router.get("/targets")
async def targets(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    labels = {"job": "Job", "dag": "DAG", "mv": "Materialized view", "check": "Quality check",
              "repl": "Replication job"}
    types = sorted(ctx.registry.all("schedule_target"))
    items = [{"type": t, "label": labels.get(t, t)} for t in types]
    return {"items": items, "total": len(items)}


@router.get("/schedules/{sid}")
async def get_schedule(sid: UUID, ctx: Ctx = Depends(get_ctx)) -> Any:
    return await _get_or_404(ctx, sid)


@router.patch("/schedules/{sid}")
@router.put("/schedules/{sid}")
async def update_schedule(
    sid: UUID, body: SchedulePatch, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> Any:
    _check_edit(ctx, user, await _get_or_404(ctx, sid))
    try:
        row = await service.update_schedule(ctx, sid, body.model_dump(exclude_unset=True))
    except service.ScheduleError as e:
        raise _unprocessable(e) from e
    if row is None:
        raise HTTPException(404, "schedule not found")
    return row


@router.delete("/schedules/{sid}", status_code=204)
async def delete_schedule(sid: UUID, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> None:
    _check_edit(ctx, user, await _get_or_404(ctx, sid))
    await ctx.db.execute("DELETE FROM schedules_schedules WHERE id = %s", sid)


@router.post("/schedules/{sid}/pause")
async def pause(sid: UUID, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Any:
    _check_edit(ctx, user, await _get_or_404(ctx, sid))
    return await service.update_schedule(ctx, sid, {"enabled": False})


@router.post("/schedules/{sid}/resume")
async def resume(sid: UUID, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Any:
    _check_edit(ctx, user, await _get_or_404(ctx, sid))
    return await service.resume(ctx, sid)


@router.post("/schedules/{sid}/run-now")
async def run_now(sid: UUID, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Any:
    _check_edit(ctx, user, await _get_or_404(ctx, sid))
    fire = await service.run_now(ctx, sid)
    if fire is None:
        raise HTTPException(409, "a fire for this instant already exists")
    return fire


@router.get("/schedules/{sid}/next")
async def next_runs(sid: UUID, n: int = Query(5, ge=1, le=50), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    s = await _get_or_404(ctx, sid)
    items: list[datetime] = cronutil.upcoming(s["cron"], s["timezone"], service.utcnow(), n)
    return {"items": items, "total": len(items)}


@router.get("/schedules/{sid}/fires")
async def fires(
    sid: UUID,
    state: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    await _get_or_404(ctx, sid)
    if state and state not in FIRE_STATES:
        raise HTTPException(422, f"state must be one of {FIRE_STATES}")
    w, args = "schedule_id = %s", [sid]
    if state:
        w += " AND state = %s"
        args.append(state)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM schedules_fires WHERE {w}", *args)
    items = await ctx.db.fetch(
        f"SELECT * FROM schedules_fires WHERE {w} ORDER BY scheduled_for DESC, fired_at DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": items, "total": int(total or 0)}


@router.get("/fires")
async def all_fires(
    since: datetime | None = None,
    limit: int = Query(200, ge=1, le=2000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    """Recent fires across schedules (via schedules_fires_v)."""
    if since:
        items = await ctx.db.fetch(
            "SELECT * FROM schedules_fires_v WHERE scheduled_for >= %s ORDER BY scheduled_for DESC LIMIT %s",
            since, limit
        )
    else:
        items = await ctx.db.fetch("SELECT * FROM schedules_fires_v ORDER BY scheduled_for DESC LIMIT %s", limit)
    return {"items": items, "total": len(items)}
