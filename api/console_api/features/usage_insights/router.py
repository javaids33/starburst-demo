"""/api/v1/usage_insights"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, is_admin
from console_api.core.sqlsafe import split_fqn

from . import store
from . import suggest as sg

router = APIRouter()


def _fqn(raw: str) -> str:
    try:
        parts = split_fqn(raw)
    except Exception as e:
        raise HTTPException(422, f"invalid table fqn: {raw!r}") from e
    if len(parts) != 3:
        raise HTTPException(422, f"expected catalog.schema.table, got {raw!r}")
    return ".".join(parts)


def _k(ctx: Ctx, user: Any, min_users: int | None) -> int | None:
    # only admins may lower the anonymity threshold (for debugging)
    return min_users if min_users and is_admin(user, ctx.settings) else None


@router.get("/tables/{fqn}/insights")
@router.get("/tables/{fqn}/insights/")
async def table_insights(
    fqn: str,
    days: int = Query(store.DEFAULT_DAYS, ge=1, le=365),
    limit: int = Query(10, ge=1, le=50),
    min_users: int | None = Query(None, ge=1, le=100),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    f = _fqn(fqn)
    v = await store.viewer_scope(ctx, str(user))
    return await store.table_insights(ctx, v, f, days=days, k=_k(ctx, user, min_users), limit=limit)


@router.get("/suggest/joins")
@router.get("/suggest/joins/")
async def suggest_joins(
    left: str,
    right: str,
    days: int = Query(store.DEFAULT_DAYS, ge=1, le=365),
    min_users: int | None = Query(None, ge=1, le=100),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    lf, rf = _fqn(left), _fqn(right)
    v = await store.viewer_scope(ctx, str(user))
    k = _k(ctx, user, min_users)
    items = await store.join_suggestions(ctx, v, lf, rf, days=days, k=k)
    return {"left": lf, "right": rf, "k": k or store.k_anonymity(), "items": items, "total": len(items)}


@router.post("/suggest")
@router.post("/suggest/")
async def suggest_editor(
    body: dict[str, Any] = Body(...),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> list[dict[str, Any]]:
    """Editor completion items (bare list): join conditions after JOIN .. ON, common filters after WHERE."""
    cur = body.get("cursor")
    return await sg.suggest(
        ctx, str(user), str(body.get("sql") or ""), int(cur) if isinstance(cur, int) else None,
        body.get("catalog") or None, body.get("schema") or None,
    )
