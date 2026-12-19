"""/api/v1/catalog_rollout. Everything requires admin."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...core.context import Ctx
from ...core.deps import User, get_ctx, require_admin
from .service import RolloutEngine, RolloutError

router = APIRouter(dependencies=[Depends(require_admin)])


class PolicyBody(BaseModel):
    probe_sql: list[str] = Field(default_factory=list)
    probe_interval_s: float = Field(30, gt=0)
    watch_minutes: float = Field(10, ge=0)
    max_error_rate: float = Field(0.05, ge=0, le=1)
    max_p95_wall_ratio: float = Field(2.0, gt=0)
    min_samples: int = Field(5, ge=0)


class CreateBody(BaseModel):
    catalog: str
    properties: dict[str, Any] = Field(default_factory=dict)
    policy: PolicyBody = Field(default_factory=PolicyBody)
    note: str | None = None


def _engine(ctx: Ctx) -> RolloutEngine:
    return RolloutEngine(ctx)


async def _call(coro: Any) -> Any:
    try:
        return await coro
    except RolloutError as e:
        raise HTTPException(e.status, str(e)) from e


@router.post("/rollouts")
@router.post("/rollouts/", include_in_schema=False)
async def create_rollout(
    body: CreateBody, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)
) -> dict[str, Any]:
    policy = body.policy.model_dump()
    return await _call(_engine(ctx).create(body.catalog, body.properties, policy, str(user), body.note))


@router.get("/rollouts")
@router.get("/rollouts/", include_in_schema=False)
async def list_rollouts(
    catalog: str | None = None, state: str | None = None, limit: int = 100, ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    items = await _engine(ctx).list_runs(catalog, state, max(1, min(limit, 500)))
    return {"items": items, "total": len(items)}


@router.get("/rollouts/{run_id}")
async def get_rollout(run_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return await _call(_engine(ctx).get(run_id, with_checks=True))


@router.post("/rollouts/{run_id}/abort")
async def abort_rollout(
    run_id: int, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)
) -> dict[str, Any]:
    return await _call(_engine(ctx).abort(run_id, str(user)))


@router.post("/rollouts/{run_id}/rollback")
async def rollback_rollout(
    run_id: int, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)
) -> dict[str, Any]:
    return await _call(_engine(ctx).manual_rollback(run_id, str(user)))
