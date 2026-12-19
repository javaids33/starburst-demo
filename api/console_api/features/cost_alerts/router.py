"""/api/v1/cost_alerts: alert rules (CRUD, admin writes) and the fired alert list."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from . import store
from .evaluate import evaluate

router = APIRouter()


class RuleBody(BaseModel):
    scope: Literal["cluster", "team", "user"]
    scope_value: str = ""
    kind: Literal["daily_spike", "daily_budget", "query_cost", "monthly_budget_pct"]
    threshold: float = Field(ge=0)
    enabled: bool = True


@router.get("/rules")
async def list_rules(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await store.list_rules(ctx.db)
    return {"items": items, "total": len(items)}


@router.post("/rules", status_code=201, dependencies=[Depends(require_admin)])
async def create_rule(body: RuleBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await store.create_rule(ctx.db, body.model_dump())


@router.put("/rules/{rule_id}", dependencies=[Depends(require_admin)])
async def update_rule(rule_id: int, body: RuleBody, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    row = await store.update_rule(ctx.db, rule_id, body.model_dump())
    if row is None:
        raise HTTPException(404, "rule not found")
    return row


@router.delete("/rules/{rule_id}", dependencies=[Depends(require_admin)])
async def delete_rule(rule_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if not await store.delete_rule(ctx.db, rule_id):
        raise HTTPException(404, "rule not found")
    return {"deleted": rule_id}


@router.get("/alerts")
async def list_alerts(
    rule_id: int | None = None,
    day: date | None = None,
    scope_value: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await store.list_alerts(
        ctx.db, rule_id=rule_id, day=day, scope_value=scope_value, limit=limit, offset=offset
    )


@router.post("/evaluate", dependencies=[Depends(require_admin)])
async def evaluate_now(ctx: Ctx = Depends(get_ctx)) -> dict[str, int]:
    return await evaluate(ctx)
