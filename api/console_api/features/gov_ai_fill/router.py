"""/api/v1/gov_ai_fill"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .service import AiFillError, AiFillService, NotFound

router = APIRouter()


def svc(ctx: Ctx = Depends(get_ctx)) -> AiFillService:
    return AiFillService(ctx)


class SettingsBody(BaseModel):
    sampling: bool | None = None
    max_tables_per_run: int | None = Field(default=None, ge=1, le=1000)


@router.post("/generate")
@router.post("/generate/", include_in_schema=False)
async def generate(
    fqn: str = Query(..., description="catalog.schema.table"),
    s: AiFillService = Depends(svc),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    try:
        return await s.generate(fqn, user=str(user))
    except NotFound as e:
        raise HTTPException(404, str(e)) from e
    except AiFillError as e:
        raise HTTPException(503, str(e)) from e


@router.get("/status")
@router.get("/status/", include_in_schema=False)
async def status(s: AiFillService = Depends(svc), user: str = Depends(current_user)) -> dict[str, Any]:
    return await s.status()


@router.get("/settings")
@router.get("/settings/", include_in_schema=False)
async def get_settings(s: AiFillService = Depends(svc), user: str = Depends(require_admin)) -> dict[str, Any]:
    return await s.get_settings()


@router.put("/settings")
@router.put("/settings/", include_in_schema=False)
async def put_settings(
    body: SettingsBody, s: AiFillService = Depends(svc), user: str = Depends(require_admin)
) -> dict[str, Any]:
    return await s.put_settings(body.sampling, body.max_tables_per_run)
