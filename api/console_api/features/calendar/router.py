"""/api/v1/calendar routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx

from . import engine

router = APIRouter()

DETECT_LOOKBACK_DAYS = 30
DETECT_ROW_LIMIT = 20000


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _window(frm: datetime | None, to: datetime | None) -> tuple[datetime, datetime]:
    start = _aware(frm) if frm else datetime.now(UTC)
    end = _aware(to) if to else start + timedelta(days=7)
    if end <= start:
        raise HTTPException(422, "'to' must be after 'from'")
    return start, end


async def _load(
    ctx: Ctx, start: datetime, end: datetime, owner: str | None, target_type: str | None,
    collapse: bool = False,
) -> list[dict[str, Any]]:
    where, args = ["enabled"], []
    if owner:
        where.append("owner = %s")
        args.append(owner)
    if target_type:
        where.append("target_type = %s")
        args.append(target_type)
    schedules = await ctx.db.fetch(
        "SELECT id, name, target_type, cron, timezone, est_duration_s, created_at FROM schedules_schedules "
        f"WHERE {' AND '.join(where)}",
        *args,
    )
    fires = await ctx.db.fetch(
        "SELECT schedule_id, scheduled_for, state, duration_s FROM schedules_fires_v "
        "WHERE scheduled_for >= %s AND scheduled_for < %s",
        start, end,
    )
    try:
        return engine.build_occurrences(
            schedules, fires, start, end, datetime.now(UTC),
            collapse_over=engine.COLLAPSE_OVER if collapse else None,
        )
    except engine.TooManyOccurrences:
        raise HTTPException(
            413, f"more than {engine.MAX_OCCURRENCES} raw occurrences in range; narrow the window or filters"
        ) from None


async def _occurrences(
    ctx: Ctx, frm: datetime | None, to: datetime | None, owner: str | None, target_type: str | None
) -> dict[str, Any]:
    start, end = _window(frm, to)
    items = await _load(ctx, start, end, owner, target_type, collapse=True)
    return {"items": items, "total": len(items)}


@router.get("")
async def root(
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    owner: str | None = None,
    target_type: str | None = None,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await _occurrences(ctx, frm, to, owner, target_type)


@router.get("/occurrences")
async def occurrences(
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    owner: str | None = None,
    target_type: str | None = None,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await _occurrences(ctx, frm, to, owner, target_type)


@router.get("/conflicts")
async def conflicts(
    frm: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    min_concurrency: int = Query(3, ge=2, le=1000),
    owner: str | None = None,
    target_type: str | None = None,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    start, end = _window(frm, to)
    occ = await _load(ctx, start, end, owner, target_type)
    items = engine.find_conflicts(occ, min_concurrency)
    return {"items": items, "total": len(items)}


@router.get("/next")
async def next_up(limit: int = Query(10, ge=1, le=100), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    now = datetime.now(UTC)
    schedules = await ctx.db.fetch(
        "SELECT id, name, target_type, cron, timezone, est_duration_s, created_at FROM schedules_schedules "
        "WHERE enabled"
    )
    items: list[dict[str, Any]] = []
    for s in schedules:
        # croniter yields in order, so the first `limit` per schedule are enough for the global top `limit`.
        if not croniter.is_valid(s["cron"]):
            continue
        it = croniter(s["cron"], now.astimezone(engine.get_tz(s.get("timezone"))))
        dur = int(s.get("est_duration_s") or engine.DEFAULT_DURATION_S)
        for _ in range(limit):
            t = it.get_next(datetime).astimezone(UTC)
            items.append({
                "schedule_id": str(s["id"]), "name": s["name"], "target_type": s["target_type"],
                "start": t, "end": t + timedelta(seconds=dur), "state": "planned",
            })
    items.sort(key=lambda o: (o["start"], o["name"]))
    items = items[:limit]
    return {"items": items, "total": len(items)}


@router.get("/detected")
async def detected(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=DETECT_LOOKBACK_DAYS)
    rows = await ctx.db.fetch(
        "SELECT fingerprint, user_name, source, sql, COALESCE(create_time, end_time) AS ts FROM query_events "
        "WHERE NOT internal AND fingerprint IS NOT NULL AND state = 'FINISHED' "
        "AND COALESCE(create_time, end_time) >= %s "
        "AND fingerprint NOT IN (SELECT fingerprint FROM calendar_adopted) "
        "ORDER BY fingerprint, COALESCE(create_time, end_time) LIMIT %s",
        since, DETECT_ROW_LIMIT,
    )
    items = engine.detect_periodic(rows)
    return {"items": items, "total": len(items)}


class AdoptIn(BaseModel):
    schedule_id: UUID | None = None


@router.post("/detected/{fingerprint}/adopt", status_code=201)
async def adopt(
    fingerprint: str, body: AdoptIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    await ctx.db.execute(
        "INSERT INTO calendar_adopted (fingerprint, schedule_id, adopted_by) VALUES (%s, %s, %s) "
        "ON CONFLICT (fingerprint) DO UPDATE SET schedule_id = EXCLUDED.schedule_id, adopted_by = EXCLUDED.adopted_by, "
        "adopted_at = now()",
        fingerprint, body.schedule_id, str(user),
    )
    return {"fingerprint": fingerprint, "schedule_id": str(body.schedule_id) if body.schedule_id else None}
