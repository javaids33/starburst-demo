"""/api/v1/event_triggers routes."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin

from . import service

router = APIRouter()


class TriggerIn(BaseModel):
    target_type: Literal["job", "dag", "mv"]
    target_id: str = Field(min_length=1, max_length=300)
    watch_fqn: str = Field(min_length=1, max_length=400)
    debounce_s: int = Field(default=60, ge=0, le=86400)
    enabled: bool = True


class TriggerPatch(BaseModel):
    debounce_s: int | None = Field(default=None, ge=0, le=86400)
    enabled: bool | None = None


async def _get_or_404(ctx: Ctx, tid: UUID) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM event_triggers_triggers WHERE id = %s", tid)
    if row is None:
        raise HTTPException(404, "trigger not found")
    return row


def _check_edit(ctx: Ctx, user: Any, row: dict[str, Any]) -> None:
    if not (is_admin(user, ctx.settings) or (row.get("owner") and row["owner"] == str(user))):
        raise HTTPException(403, "only the owner or an admin can change this trigger")


async def _list(ctx: Ctx, target_type: str | None, target_id: str | None, watch_fqn: str | None,
                limit: int, offset: int) -> dict[str, Any]:
    where, args = [], []
    for col, val in (("target_type", target_type), ("target_id", target_id), ("watch_fqn", watch_fqn)):
        if val:
            where.append(f"{col} = %s")
            args.append(val.lower() if col == "watch_fqn" else val)
    w = f" WHERE {' AND '.join(where)}" if where else ""
    total = await ctx.db.fetchval(f"SELECT count(*) FROM event_triggers_triggers{w}", *args)
    items = await ctx.db.fetch(
        f"SELECT * FROM event_triggers_triggers{w} ORDER BY created_at DESC LIMIT %s OFFSET %s", *args, limit, offset
    )
    return {"items": items, "total": int(total or 0)}


@router.get("")
async def root_list(target_type: str | None = None, target_id: str | None = None, watch_fqn: str | None = None,
                    limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                    ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _list(ctx, target_type, target_id, watch_fqn, limit, offset)


@router.get("/triggers")
async def list_triggers(target_type: str | None = None, target_id: str | None = None, watch_fqn: str | None = None,
                        limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                        ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _list(ctx, target_type, target_id, watch_fqn, limit, offset)


@router.post("/triggers", status_code=201)
async def create_trigger(body: TriggerIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> Any:
    try:
        return await service.create(ctx, body.model_dump(), owner=str(user))
    except service.DuplicateTrigger as e:
        raise HTTPException(409, str(e)) from e
    except service.TriggerError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/targets")
async def targets(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    labels = {"job": "Job", "dag": "DAG", "mv": "Materialized view"}
    installed = set(ctx.registry.all("schedule_target"))
    items = [{"type": t, "label": labels[t]} for t in service.TARGET_TYPES if t in installed]
    return {"items": items, "total": len(items)}


@router.get("/triggers/{tid}")
async def get_trigger(tid: UUID, ctx: Ctx = Depends(get_ctx)) -> Any:
    return await _get_or_404(ctx, tid)


@router.patch("/triggers/{tid}")
async def patch_trigger(tid: UUID, body: TriggerPatch, ctx: Ctx = Depends(get_ctx),
                        user: str = Depends(current_user)) -> Any:
    row = await _get_or_404(ctx, tid)
    _check_edit(ctx, user, row)
    return await service.patch(ctx, row, body.model_dump())


@router.delete("/triggers/{tid}", status_code=204)
async def delete_trigger(tid: UUID, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> None:
    row = await _get_or_404(ctx, tid)
    _check_edit(ctx, user, row)
    await ctx.db.execute("DELETE FROM event_triggers_triggers WHERE id = %s", tid)
