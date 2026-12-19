from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin

from . import service

router = APIRouter(tags=["subscriptions"])

Severity = Literal["info", "warning", "critical"]


class SubBody(BaseModel):
    subject_fqn: str = Field(min_length=1)
    subscriber: str | None = None  # defaults to the caller; 'team:<name>' for a team
    channel_id: int | None = None
    include_upstream: bool = True
    kinds: list[str] = Field(default_factory=list)
    min_severity: Severity = "info"


class SubPatch(BaseModel):
    channel_id: int | None = None
    include_upstream: bool | None = None
    kinds: list[str] | None = None
    min_severity: Severity | None = None


class SimulateBody(BaseModel):
    fqn: str
    kind: str = "write_failed"
    severity: Severity = "warning"


def _can_manage(ctx: Ctx, user: str, sub: dict[str, Any]) -> bool:
    return sub["subscriber"] == user or is_admin(user, ctx.settings)


async def _my_subscribers(ctx: Ctx, user: str) -> list[str]:
    out = [user]
    teams = ctx.registry.get("service", "teams")
    if teams is not None:
        try:
            t = await teams.team_of_user(user)
            if t:
                out.append(f"team:{t}")
        except Exception:
            ctx.log.debug("subscriptions: team lookup failed", exc_info=True)
    return out


@router.get("/subs")
async def list_subs(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    if is_admin(user, ctx.settings):
        rows = await ctx.db.fetch("SELECT * FROM subscriptions_subs ORDER BY id")
    else:
        rows = await ctx.db.fetch(
            "SELECT * FROM subscriptions_subs WHERE subscriber = ANY(%s) ORDER BY id", await _my_subscribers(ctx, user)
        )
    return {"items": rows, "total": len(rows)}


@router.get("/mine")
async def mine(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT * FROM subscriptions_subs WHERE subscriber = ANY(%s) ORDER BY subject_fqn, id",
        await _my_subscribers(ctx, user),
    )
    rows = await service.enrich(ctx, rows)
    return {"items": rows, "total": len(rows)}


@router.post("/subs", status_code=201)
async def create_sub(
    body: SubBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    subscriber = body.subscriber or user
    if subscriber != user and not is_admin(user, ctx.settings) and subscriber not in await _my_subscribers(ctx, user):
        raise HTTPException(403, "cannot subscribe someone else")
    fqn = body.subject_fqn.strip().lower()
    if len([p for p in fqn.split(".") if p]) != 3:
        raise HTTPException(422, "subject_fqn must be catalog.schema.table")
    row = await ctx.db.fetchrow(
        "INSERT INTO subscriptions_subs (subject_fqn, subscriber, channel_id, include_upstream, kinds, min_severity) "
        "VALUES (%s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (subject_fqn, subscriber, COALESCE(channel_id, 0)) DO UPDATE SET "
        "include_upstream = EXCLUDED.include_upstream, kinds = EXCLUDED.kinds, min_severity = EXCLUDED.min_severity "
        "RETURNING *",
        fqn, subscriber, body.channel_id, body.include_upstream, body.kinds, body.min_severity,
    )
    assert row is not None
    return row


async def _load(ctx: Ctx, sub_id: int, user: str) -> dict[str, Any]:
    row = await ctx.db.fetchrow("SELECT * FROM subscriptions_subs WHERE id = %s", sub_id)
    if row is None:
        raise HTTPException(404, "subscription not found")
    if not _can_manage(ctx, user, row) and row["subscriber"] not in await _my_subscribers(ctx, user):
        raise HTTPException(403, "not your subscription")
    return row


@router.get("/subs/{sub_id}")
async def get_sub(sub_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _load(ctx, sub_id, user)


@router.put("/subs/{sub_id}")
async def update_sub(
    sub_id: int, body: SubPatch, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    cur = await _load(ctx, sub_id, user)
    fields = body.model_dump(exclude_unset=True)
    merged = {**cur, **fields}
    row = await ctx.db.fetchrow(
        "UPDATE subscriptions_subs SET channel_id = %s, include_upstream = %s, kinds = %s, min_severity = %s "
        "WHERE id = %s RETURNING *",
        merged["channel_id"], merged["include_upstream"], merged["kinds"], merged["min_severity"], sub_id,
    )
    return row or cur


@router.delete("/subs/{sub_id}")
async def delete_sub(sub_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    await _load(ctx, sub_id, user)
    await ctx.db.execute("DELETE FROM subscriptions_subs WHERE id = %s", sub_id)
    return {"deleted": sub_id}


@router.post("/simulate")
async def simulate(
    body: SimulateBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    """Dry run: who would be notified if `fqn` had an incident of `kind`, and via which lineage path."""
    matches = await service.match(ctx, body.fqn, body.kind, body.severity)
    items = [
        {"sub_id": m["id"], "subscriber": m["subscriber"], "subject_fqn": m["subject_fqn"],
         "channel_id": m["channel_id"], "path": m["path"], "path_text": " -> ".join(m["path"])}
        for m in matches
    ]
    return {"items": items, "total": len(items)}
