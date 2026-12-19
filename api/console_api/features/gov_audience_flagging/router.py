"""/api/v1/gov_audience_flagging"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

router = APIRouter(tags=["gov_audience_flagging"])

Scope = Literal["team", "org", "external"]
Status = Literal["open", "acknowledged", "waived"]


class PolicyItem(BaseModel):
    sensitivity: str
    max_audience_scope: Scope


class PolicyBody(BaseModel):
    items: list[PolicyItem]


class WaiveBody(BaseModel):
    reason: str


async def _consumers_updated_at(ctx: Ctx) -> Any:
    try:
        return await ctx.db.fetchval("SELECT max(updated_at) FROM impact_analysis_consumers_v")
    except Exception:
        return None


@router.get("/policy")
@router.get("/policy/", include_in_schema=False)
async def get_policy(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT sensitivity, max_audience_scope FROM gov_audience_flagging_policy ORDER BY sensitivity"
    )
    return {"items": rows, "total": len(rows), "consumers_updated_at": await _consumers_updated_at(ctx)}


@router.put("/policy", dependencies=[Depends(require_admin)])
@router.put("/policy/", include_in_schema=False, dependencies=[Depends(require_admin)])
async def put_policy(body: PolicyBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    for it in body.items:
        s = it.sensitivity.strip().lower()
        if not s:
            raise HTTPException(422, "sensitivity required")
        await ctx.db.execute(
            "INSERT INTO gov_audience_flagging_policy (sensitivity, max_audience_scope) VALUES (%s, %s) "
            "ON CONFLICT (sensitivity) DO UPDATE SET max_audience_scope = EXCLUDED.max_audience_scope",
            s, it.max_audience_scope,
        )
    return await get_policy(ctx)


@router.get("/flags")
@router.get("/flags/", include_in_schema=False)
async def list_flags(
    status: Status | None = None, fqn: str | None = None, ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    clauses, args = [], []
    if status:
        clauses.append("status = %s")
        args.append(status)
    if fqn:
        clauses.append("fqn = %s")
        args.append(fqn.lower())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = await ctx.db.fetch(
        f"SELECT * FROM gov_audience_flagging_flags {where} ORDER BY last_seen DESC, id DESC", *args
    )
    return {"items": rows, "total": len(rows)}


async def _transition(ctx: Ctx, flag_id: int, status: str, reason: str | None, user: str) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "UPDATE gov_audience_flagging_flags SET status = %s, waiver_reason = COALESCE(%s, waiver_reason) "
        "WHERE id = %s RETURNING *",
        status, reason, flag_id,
    )
    if row is None:
        raise HTTPException(404, "flag not found")
    incidents = ctx.registry.service("incidents")
    if incidents is not None:
        try:
            await incidents.resolve(dedup_key=f"audience:{flag_id}", resolution=f"{status} by {user}")
        except Exception:
            ctx.log.warning("could not resolve incident for flag %s", flag_id, exc_info=True)
    return row


@router.post("/flags/{flag_id}/ack")
async def ack(flag_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    return await _transition(ctx, flag_id, "acknowledged", None, str(user))


@router.post("/flags/{flag_id}/waive")
async def waive(
    flag_id: int, body: WaiveBody, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    if not body.reason.strip():
        raise HTTPException(422, "waiver reason required")
    return await _transition(ctx, flag_id, "waived", body.reason.strip(), str(user))
