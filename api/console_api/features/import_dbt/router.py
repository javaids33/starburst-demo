"""/api/v1/import_dbt"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from ...core.context import Ctx
from ...core.deps import current_user, get_ctx
from . import service
from .plan import PlanError, build_plan

router = APIRouter()

OPTION_KEYS = ("overrides", "default_catalog", "dag_name", "team", "project", "include_tests")


def _plan(body: dict[str, Any], user: str | None = None) -> tuple[Any, dict[str, Any]]:
    manifest = body.get("manifest")
    if manifest is None:
        raise HTTPException(422, "body must contain 'manifest' (the contents of target/manifest.json)")
    opts = {k: body[k] for k in OPTION_KEYS if k in body and body[k] is not None}
    if "overrides" in opts and not isinstance(opts["overrides"], dict):
        raise HTTPException(422, "overrides must be an object")
    if user is not None:
        opts["owner"] = user
    try:
        return build_plan(manifest, opts), opts
    except PlanError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/preview")
@router.post("/preview/")
async def preview(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                  user: str = Depends(current_user)) -> dict[str, Any]:
    plan, _ = _plan(body)
    out = plan.public()
    if ctx.registry.service("jobs") is not None and ctx.registry.service("managed_mv") is not None:
        try:
            out["conflicts"] = await service.conflicts(ctx, plan)
        except Exception:
            out["conflicts"] = []
    else:
        out["conflicts"] = []
    return out


@router.post("/apply", status_code=201)
@router.post("/apply/", status_code=201)
async def apply(body: dict[str, Any] = Body(...), ctx: Ctx = Depends(get_ctx),
                user: str = Depends(current_user)) -> dict[str, Any]:
    plan, opts = _plan(body, str(user))
    try:
        return await service.apply(ctx, plan, str(user), opts)
    except service.Conflict as e:
        raise HTTPException(409, str(e)) from e
    except service.Unavailable as e:
        raise HTTPException(503, str(e)) from e
    except service.PolicyError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:
        name = type(e).__name__
        if name in ("MvError", "JobError", "DagError"):
            raise HTTPException(422, str(e)) from e
        if name == "Conflict":
            raise HTTPException(409, str(e)) from e
        raise


@router.get("/batches")
@router.get("/batches/")
async def list_batches(ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    items = await service.list_batches(ctx)
    return {"items": items, "total": len(items)}


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: str, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict[str, Any]:
    b = await service.get_batch(ctx, batch_id)
    if b is None:
        raise HTTPException(404, f"batch not found: {batch_id}")
    return b
