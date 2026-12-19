"""/api/v1/gov_owner_inference"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import User, current_user, get_ctx, require_admin

from .service import InvalidFqn, OwnerInferenceService, canonical_fqn, process_once

router = APIRouter()


class ServiceAccountBody(BaseModel):
    user_name: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=500)


class ServiceAccountUpdate(BaseModel):
    note: str = Field(default="", max_length=500)


def _clean_user(name: str) -> str:
    name = (name or "").strip()
    if not name or any(c.isspace() for c in name):
        raise HTTPException(422, "user_name must be a non-empty name without whitespace")
    return name


@router.get("/writers")
async def writers(
    fqn: str = Query(...), ctx: Ctx = Depends(get_ctx), user: User = Depends(current_user)
) -> dict[str, Any]:
    try:
        rows = await OwnerInferenceService(ctx).writers(fqn)
    except InvalidFqn as e:
        raise HTTPException(422, str(e)) from e
    items = [
        {
            "fqn": r["fqn"],
            "user_name": r["user_name"],
            "writes": int(r["writes"]),
            "last_write_at": r["last_write_at"],
            "groups": list(r["last_groups"] or []),
        }
        for r in rows
    ]
    return {"fqn": canonical_fqn(fqn), "items": items, "total": len(items)}


@router.get("/service-accounts")
@router.get("/service-accounts/")
async def list_service_accounts(ctx: Ctx = Depends(get_ctx), user: User = Depends(current_user)) -> dict[str, Any]:
    items = await OwnerInferenceService(ctx).list_service_accounts()
    return {"items": items, "total": len(items)}


@router.post("/service-accounts", status_code=201)
@router.post("/service-accounts/", status_code=201)
async def create_service_account(
    body: ServiceAccountBody, ctx: Ctx = Depends(get_ctx), user: User = Depends(require_admin)
) -> dict[str, Any]:
    name = _clean_user(body.user_name)
    return await OwnerInferenceService(ctx).upsert_service_account(name, body.note, str(user))


@router.put("/service-accounts/{user_name}")
async def update_service_account(
    user_name: str, body: ServiceAccountUpdate, ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)
) -> dict[str, Any]:
    row = await OwnerInferenceService(ctx).update_service_account(_clean_user(user_name), body.note)
    if row is None:
        raise HTTPException(404, "service account not found")
    return row


@router.delete("/service-accounts/{user_name}")
async def delete_service_account(
    user_name: str, ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)
) -> dict[str, Any]:
    if not await OwnerInferenceService(ctx).delete_service_account(_clean_user(user_name)):
        raise HTTPException(404, "service account not found")
    return {"deleted": True, "user_name": user_name}


@router.post("/run")
async def run_now(ctx: Ctx = Depends(get_ctx), _: User = Depends(require_admin)) -> dict[str, Any]:
    return await process_once(ctx)
