# ruff: noqa: E501
"""/api/v1/releases routes."""

from __future__ import annotations

import difflib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin, require_admin

from . import catalog as cat_mod
from . import live
from .service import NotFound, ReleaseError, ReleaseService, StateError

router = APIRouter()


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as e:
        raise HTTPException(404, str(e)) from e
    except StateError as e:
        raise HTTPException(409, str(e)) from e
    except (ReleaseError, live.LiveError, cat_mod.CatalogError) as e:
        raise HTTPException(422, str(e)) from e


def svc(ctx: Ctx = Depends(get_ctx)) -> ReleaseService:
    return ReleaseService(ctx)


class ReleaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    target_env: str = Field(default="prod", min_length=1, max_length=60)
    catalog: str | None = Field(default=None, max_length=200)
    source_kind: str = "ddl"
    source: dict[str, Any] = Field(default_factory=dict)


class ReleasePatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    target_env: str | None = Field(default=None, max_length=60)
    catalog: str | None = Field(default=None, max_length=200)
    source_kind: str | None = None
    source: dict[str, Any] | None = None


class ScheduleIn(BaseModel):
    window_start: datetime


@router.get("/meta")
async def meta(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    names = ("sql_lint", "impact_analysis", "lineage", "schedules", "notify", "gov_tags", "catalog_as_code")
    return {
        "user": str(user), "can_admin": is_admin(user, ctx.settings),
        "services": {n: ctx.registry.service(n) is not None for n in names},
    }


@router.get("")
@router.get("/", include_in_schema=False)
async def list_releases(
    state: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    s: ReleaseService = Depends(svc),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    with _errors():
        out = await s.list_releases(state, limit, offset)
    out["can_admin"] = is_admin(user, ctx.settings)
    return out


@router.get("/upcoming")
async def upcoming(limit: int = Query(20, ge=1, le=200), s: ReleaseService = Depends(svc)) -> dict[str, Any]:
    items = await s.upcoming(limit)
    return {"items": items, "total": len(items)}


@router.get("/export")
async def export_catalog(
    catalog: str = Query(..., min_length=1, max_length=200),
    schemas: str | None = Query(None, description="comma-separated schema names; default all"),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    """The live catalog as `trino-console-catalog/1` JSON (tables + columns, views, materialized views)."""
    wanted = [x.strip() for x in schemas.split(",") if x.strip()] if schemas else None
    with _errors():
        cat = await live.live_catalog(ctx, catalog, wanted, str(user))
    return cat_mod.to_json(cat)


@router.post("", status_code=201)
@router.post("/", status_code=201, include_in_schema=False)
async def create(
    body: ReleaseIn,
    plan: bool = Query(True, description="plan immediately after creating"),
    s: ReleaseService = Depends(svc),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    with _errors():
        rel = await s.create(str(user), body.model_dump())
        plan_error = None
        if plan:
            try:
                await s.plan(rel["id"], str(user))
            except ReleaseError as e:
                plan_error = str(e)
        out = await s.get(rel["id"])
    if plan_error:
        out["plan_error"] = plan_error
    return out


@router.get("/{rid}")
async def get_release(
    rid: int, s: ReleaseService = Depends(svc), ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    with _errors():
        out = await s.get(rid)
    out["can_admin"] = is_admin(user, ctx.settings)
    return out


@router.put("/{rid}")
@router.patch("/{rid}", include_in_schema=False)
async def update(
    rid: int, body: ReleasePatch, s: ReleaseService = Depends(svc), user: str = Depends(current_user)
) -> dict[str, Any]:
    with _errors():
        await s.update(rid, str(user), body.model_dump(exclude_unset=True))
        return await s.get(rid)


@router.delete("/{rid}", status_code=204)
async def delete(rid: int, s: ReleaseService = Depends(svc), user: str = Depends(current_user)) -> None:
    with _errors():
        await s.delete(rid, str(user))


@router.post("/{rid}/plan")
async def plan(rid: int, s: ReleaseService = Depends(svc), user: str = Depends(current_user)) -> dict[str, Any]:
    with _errors():
        return await s.plan(rid, str(user))


@router.post("/{rid}/approve")
async def approve(rid: int, s: ReleaseService = Depends(svc), user: str = Depends(require_admin)) -> dict[str, Any]:
    with _errors():
        return await s.approve(rid, str(user))


@router.post("/{rid}/schedule")
async def schedule(
    rid: int, body: ScheduleIn, s: ReleaseService = Depends(svc), user: str = Depends(require_admin)
) -> dict[str, Any]:
    with _errors():
        return await s.schedule(rid, str(user), body.window_start)


@router.post("/{rid}/unschedule")
async def unschedule(rid: int, s: ReleaseService = Depends(svc), user: str = Depends(require_admin)) -> dict[str, Any]:
    with _errors():
        return await s.unschedule(rid, str(user))


@router.post("/{rid}/apply", status_code=202)
async def apply(
    rid: int,
    wait: bool = Query(False, description="run inline and return the finished release"),
    s: ReleaseService = Depends(svc),
    user: str = Depends(require_admin),
) -> dict[str, Any]:
    with _errors():
        run_id = await s.start_apply(rid, str(user), trigger="manual", wait=wait)
        out = await s.get(rid)
    out["run_id"] = run_id
    return out


@router.post("/{rid}/rollback", status_code=202)
async def rollback(
    rid: int,
    wait: bool = Query(False),
    s: ReleaseService = Depends(svc),
    user: str = Depends(require_admin),
) -> dict[str, Any]:
    with _errors():
        await s.start_rollback(rid, str(user), wait=wait)
        return await s.get(rid)


@router.get("/{rid}/diff")
async def diff(rid: int, s: ReleaseService = Depends(svc)) -> dict[str, Any]:
    """Per step before/after with a unified diff (what the object looks like now vs after the step)."""
    with _errors():
        rel = await s.get(rid)
    items = []
    for st in rel["steps"]:
        before, after = st["before_text"] or "", st["after_text"] or ""
        lines = list(
            difflib.unified_diff(
                before.splitlines(), after.splitlines(), "before", "after", lineterm="", n=3
            )
        )
        items.append({
            "idx": st["idx"], "kind": st["kind"], "object_fqn": st["object_fqn"], "sql": st["sql"],
            "before": before, "after": after, "unified": "\n".join(lines),
        })
    return {"release_id": rid, "items": items}
