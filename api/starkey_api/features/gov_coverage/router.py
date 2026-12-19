"""/api/v1/gov_coverage"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import User, current_user, get_ctx, require_admin
from starkey_api.core.sqlsafe import split_fqn

from .service import FIELDS, gaps, load_rows, summarize

log = logging.getLogger("starkey.gov_coverage")

router = APIRouter()

FILL_FEATURES = ("gov_owner_inference", "gov_ai_fill")


class FillBody(BaseModel):
    fqns: list[str] = Field(min_length=1, max_length=200)


def _installed(request: Request, feature_id: str) -> bool:
    states = getattr(request.app.state, "features", None) or {}
    state = states.get(feature_id)
    return state is not None and state.status == "ok"


def _canonical(raw: str) -> str:
    try:
        parts = split_fqn((raw or "").strip())
    except ValueError as e:
        raise HTTPException(422, f"invalid fqn: {raw!r}") from e
    if not parts or any(not p or any(c.isspace() for c in p) for p in parts) or len(parts) > 4:
        raise HTTPException(422, f"invalid fqn: {raw!r}")
    return ".".join(parts)


@router.get("/summary")
async def summary(
    catalog: str | None = Query(None, description="restrict to one catalog"),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    return summarize(await load_rows(ctx, catalog))


@router.get("/gaps")
async def list_gaps(
    missing: str = Query("owner", description=f"one of {', '.join(FIELDS)}"),
    schema: str | None = Query(None, description="'catalog.schema' or a bare schema name"),
    catalog: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    if missing not in FIELDS:
        raise HTTPException(422, f"missing must be one of {', '.join(FIELDS)}")
    rows = await load_rows(ctx, catalog)
    found = gaps(rows, missing, catalog=catalog.lower() if catalog else None,
                 schema=schema.lower() if schema else None)
    return {
        "items": found[offset: offset + limit],
        "total": len(found),
        "limit": limit,
        "offset": offset,
        "missing": missing,
    }


@router.post("/gaps/fill")
async def fill_gaps(
    body: FillBody,
    request: Request,
    ctx: Ctx = Depends(get_ctx),
    _: User = Depends(require_admin),
) -> dict[str, Any]:
    """Run the fill features that are installed. Features that are not installed report 'not installed'."""
    fqns = [_canonical(f) for f in body.fqns]
    features: dict[str, Any] = {}

    if _installed(request, "gov_owner_inference"):
        from starkey_api.features.gov_owner_inference.service import process_once

        features["gov_owner_inference"] = {"status": "ran", "result": await process_once(ctx)}
    else:
        features["gov_owner_inference"] = {"status": "not installed"}

    if _installed(request, "gov_ai_fill"):
        svc = ctx.registry.get("service", "gov_ai_fill")
        generate = getattr(svc, "generate", None) if svc is not None else None
        if generate is None:
            features["gov_ai_fill"] = {"status": "unavailable", "error": "gov_ai_fill exposes no generate()"}
        else:
            results = []
            for fqn in fqns:
                try:
                    await generate(fqn)
                    results.append({"fqn": fqn, "status": "ok"})
                except Exception as e:  # one failing table does not abort the rest
                    log.warning("gov_ai_fill failed for %s: %s", fqn, e)
                    results.append({"fqn": fqn, "status": "failed", "error": str(e)})
            features["gov_ai_fill"] = {"status": "ran", "results": results}
    else:
        features["gov_ai_fill"] = {"status": "not installed"}

    return {"fqns": fqns, "features": features}
