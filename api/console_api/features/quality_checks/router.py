"""/api/v1/quality_checks"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx, is_admin, require_admin
from . import engine, service, templates

router = APIRouter()


def _raise(e: Exception) -> None:
    if isinstance(e, templates.CheckSpecError):
        raise HTTPException(422, str(e)) from e
    if isinstance(e, service.Conflict):
        raise HTTPException(409, str(e)) from e
    if isinstance(e, service.NotFound):
        raise HTTPException(404, f"check not found: {e.args[0] if e.args else ''}") from e
    raise e


def _need_admin_for_sql(ctx: Ctx, user: Any, kind: str | None) -> None:
    if kind in templates.RAW_SQL_KINDS and not is_admin(user, ctx.settings):
        raise HTTPException(403, f"check kind {kind!r} runs arbitrary SQL and needs an admin")


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


async def _schedules(ctx: Ctx, check_id: int) -> list[dict[str, Any]]:
    svc = ctx.registry.service("schedules")
    if svc is None:
        return []
    try:
        return list(await _maybe(svc.list_for_target("check", check_id)) or [])
    except Exception:
        ctx.log.warning("schedules lookup failed", exc_info=True)
        return []


async def _view(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    scheds = await _schedules(ctx, row["id"])
    first = scheds[0] if scheds else None
    return {**row, "cron": first["cron"] if first else None, "timezone": first.get("timezone") if first else None,
            "schedules": [{"id": str(s["id"]), "name": s["name"], "cron": s["cron"], "enabled": s["enabled"]}
                          for s in scheds]}


async def _apply_cron(ctx: Ctx, row: dict[str, Any], body: dict[str, Any]) -> None:
    """Create/update (cron set) or pause (cron cleared / check disabled) the check's schedule."""
    sched = ctx.registry.service("schedules")
    has_cron = "cron" in body
    cron = body.get("cron") or None
    if sched is None:
        if cron:
            raise HTTPException(409, "the schedules feature is not installed")
        return
    if cron:
        try:
            await _maybe(sched.upsert_for_target(
                "check", row["id"], cron, target_name=row["name"], timezone=body.get("timezone"),
                owner=row.get("owner"), enabled=row["enabled"]))
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    elif has_cron or not row["enabled"]:
        await _maybe(sched.pause_for_target("check", row["id"]))


@router.get("/checks")
@router.get("/checks/")
async def list_checks(
    fqn: str | None = None, enabled: bool | None = None, limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    rows, total = await service.list_checks(ctx, fqn, enabled, limit, offset)
    return {"items": rows, "total": total}


@router.post("/checks", status_code=201)
@router.post("/checks/", status_code=201)
async def create_check(
    body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    _need_admin_for_sql(ctx, user, body.get("kind"))
    spec = {k: v for k, v in body.items() if k not in ("cron", "timezone")}
    try:
        row = await service.create(ctx, spec, created_by=str(user))
    except Exception as e:
        _raise(e)
        raise
    try:
        await _apply_cron(ctx, row, body)
    except HTTPException:
        await service.delete(ctx, row["id"])
        raise
    return await _view(ctx, row)


@router.get("/checks/{check_id}")
async def get_check(check_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    row = await service.get(ctx, check_id)
    if row is None:
        raise HTTPException(404, f"check not found: {check_id}")
    return await _view(ctx, row)


@router.put("/checks/{check_id}")
async def update_check(
    check_id: int, body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    cur = await service.get(ctx, check_id)
    if cur is None:
        raise HTTPException(404, f"check not found: {check_id}")
    _need_admin_for_sql(ctx, user, cur["kind"])
    _need_admin_for_sql(ctx, user, body.get("kind"))
    patch = {k: v for k, v in body.items() if k not in ("cron", "timezone", "id")}
    try:
        row = await service.update(ctx, check_id, patch)
    except Exception as e:
        _raise(e)
        raise
    await _apply_cron(ctx, row, body)
    return await _view(ctx, row)


@router.delete("/checks/{check_id}")
async def delete_check(
    check_id: int, ctx: Ctx = Depends(get_ctx), user: Any = Depends(require_admin)
) -> dict[str, Any]:
    if not await service.delete(ctx, check_id):
        raise HTTPException(404, f"check not found: {check_id}")
    sched = ctx.registry.service("schedules")
    if sched is not None:
        # remove (not just pause) so the unique 'check:<name>' schedule name is freed for re-creation
        remover = getattr(sched, "delete_for_target", None)
        await _maybe(remover("check", check_id) if remover else sched.pause_for_target("check", check_id))
    return {"deleted": True, "id": check_id}


@router.post("/checks/{check_id}/run")
async def run_check(check_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    row = await service.get(ctx, check_id)
    if row is None:
        raise HTTPException(404, f"check not found: {check_id}")
    return await engine.run_check(ctx, row, trigger="manual")


@router.get("/checks/{check_id}/runs")
async def check_runs(
    check_id: int, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user),
) -> dict[str, Any]:
    if await service.get(ctx, check_id) is None:
        raise HTTPException(404, f"check not found: {check_id}")
    rows, total = await service.list_runs(ctx, check_id, limit, offset)
    return {"items": rows, "total": total}


@router.get("/summary")
@router.get("/summary/")
async def summary(
    fqn: str | None = None, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    rows = await service.summary(ctx, fqn)
    return {"items": rows, "total": len(rows)}
