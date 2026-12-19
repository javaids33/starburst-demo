"""HTTP API: /api/v1/pod_policy_compiler/...

GET    /policies[?tenant=]      {items, total} (admin)
POST   /policies                create/replace for (tenant, schema, table) (admin); 422 on a disallowed expression
GET    /policies/{id}           (admin)
PUT    /policies/{id}           (admin)
DELETE /policies/{id}           (admin)
POST   /compile {tenant}        -> {tenant, policy_version, tables:[{schema, table, select_sql}]}
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .service import DryRunError, PolicyService
from .validate import PolicyError

router = APIRouter(tags=["pod_policy_compiler"])


class PolicyIn(BaseModel):
    tenant: str = Field(min_length=1, max_length=120)
    schema_name: str = Field(min_length=1, max_length=128)
    table_name: str = Field(min_length=1, max_length=128)
    row_filter_sql: str | None = Field(default=None, max_length=2000)
    deny_columns: list[str] = Field(default_factory=list, max_length=500)
    mask_columns: dict[str, str] = Field(default_factory=dict)
    default_deny_pii: bool = False


class CompileIn(BaseModel):
    tenant: str = Field(min_length=1, max_length=120)


def _svc(ctx: Ctx) -> PolicyService:
    return PolicyService(ctx)


def _unprocessable(e: PolicyError) -> HTTPException:
    return HTTPException(422, str(e))


@router.get("/policies", dependencies=[Depends(require_admin)])
@router.get("/policies/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def list_policies(tenant: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await _svc(ctx).list_policies(tenant)
    return {"items": items, "total": len(items)}


@router.post("/policies", dependencies=[Depends(require_admin)])
@router.post("/policies/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def create_policy(
    body: PolicyIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        return await _svc(ctx).upsert(body.model_dump(), str(user))
    except PolicyError as e:
        raise _unprocessable(e) from e


@router.get("/policies/{policy_id}", dependencies=[Depends(require_admin)])
async def get_policy(policy_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    p = await _svc(ctx).get_policy(policy_id)
    if p is None:
        raise HTTPException(404, "policy not found")
    return p


@router.put("/policies/{policy_id}", dependencies=[Depends(require_admin)])
async def update_policy(policy_id: int, body: PolicyIn, ctx: Ctx = Depends(get_ctx),
                        user: str = Depends(current_user)) -> dict[str, Any]:
    try:
        return await _svc(ctx).upsert(body.model_dump(), str(user), policy_id=policy_id)
    except PolicyError as e:
        raise _unprocessable(e) from e
    except LookupError as e:
        raise HTTPException(404, "policy not found") from e


@router.delete("/policies/{policy_id}", dependencies=[Depends(require_admin)])
async def delete_policy(policy_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if not await _svc(ctx).delete(policy_id):
        raise HTTPException(404, "policy not found")
    return {"deleted": True, "id": policy_id}


@router.post("/compile")
@router.post("/compile/", include_in_schema=False)
async def compile_tenant(
    body: CompileIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    try:
        return await _svc(ctx).compile_tenant(body.tenant, str(user))
    except DryRunError as e:
        raise HTTPException(422, str(e)) from e
    except PolicyError as e:
        raise _unprocessable(e) from e
