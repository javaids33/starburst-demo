"""/api/v1/nl2sql_context"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from starkey_api.core.context import Ctx
from starkey_api.core.deps import User, get_ctx, require_admin

from .service import Nl2SqlContextService
from .worker import process_once

router = APIRouter()


@router.get("/prompt")
@router.get("/prompt/")
async def prompt(
    question: str = "",
    catalog: str | None = None,
    schema: str | None = None,
    budget_tokens: int = Query(6000, ge=1, le=200000),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    return await Nl2SqlContextService(ctx).prompt(question, catalog, schema, budget_tokens)


@router.post("/refresh")
@router.post("/refresh/")
async def refresh(ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)) -> dict[str, Any]:
    return await process_once(ctx)
