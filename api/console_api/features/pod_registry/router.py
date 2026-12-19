"""HTTP API: /api/v1/pod_registry/...

POST /register                 open (a pod registers itself) -> {pod_id, token}; the token is returned once
POST /{pod_id}/heartbeat       Bearer pod token (401 when missing or wrong) -> upserts tables, marks online
GET  /                         {items, total}
GET  /{pod_id}                 one pod with its tables (404 when unknown)
DELETE /{pod_id}               admin only
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .service import PodRegistryService

router = APIRouter(tags=["pod_registry"])

_IDENT = r"^[a-z_][a-z0-9_]{0,127}$"


class RegisterIn(BaseModel):
    tenant: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    version: str | None = Field(default=None, max_length=64)
    endpoint: str | None = Field(default=None, max_length=500)
    heartbeat_interval_s: int = Field(default=15, ge=1, le=3600)


class TableIn(BaseModel):
    schema_: str = Field(alias="schema", pattern=_IDENT)
    table: str = Field(pattern=_IDENT)
    alias: str | None = Field(default=None, max_length=200)
    row_filter: str | None = Field(default=None, max_length=4000)
    policy_version: str | None = Field(default=None, max_length=200)
    served_snapshot_id: int | None = Field(default=None, ge=0)
    loaded_rows: int | None = Field(default=None, ge=0)
    loaded_at: datetime | None = None

    model_config = {"populate_by_name": True}


class HeartbeatIn(BaseModel):
    tables: list[TableIn] = Field(default_factory=list, max_length=1000)
    swap_count: int = Field(default=0, ge=0)
    error: str | None = Field(default=None, max_length=2000)


def _svc(ctx: Ctx) -> PodRegistryService:
    return PodRegistryService(ctx)


def _unauthorized() -> HTTPException:
    return HTTPException(401, "invalid or missing pod token", headers={"WWW-Authenticate": "Bearer"})


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _table_dict(t: TableIn) -> dict[str, Any]:
    return {
        "schema": t.schema_,
        "table": t.table,
        "alias": t.alias,
        "row_filter": t.row_filter,
        "policy_version": t.policy_version,
        "served_snapshot_id": t.served_snapshot_id,
        "loaded_rows": t.loaded_rows,
        "loaded_at": t.loaded_at,
    }


@router.post("/register")
async def register(body: RegisterIn, ctx: Ctx = Depends(get_ctx)) -> dict[str, str]:
    return await _svc(ctx).register(
        tenant=body.tenant,
        name=body.name,
        version=body.version,
        endpoint=body.endpoint,
        heartbeat_interval_s=body.heartbeat_interval_s,
    )


@router.post("/{pod_id}/heartbeat")
async def heartbeat(
    pod_id: str,
    body: HeartbeatIn,
    authorization: str | None = Header(default=None),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    svc = _svc(ctx)
    if await svc.authenticate(pod_id, _bearer(authorization)) is None:
        raise _unauthorized()
    tables = [_table_dict(t) for t in body.tables]
    return await svc.heartbeat(pod_id, tables=tables, swap_count=body.swap_count, error=body.error)


@router.get("")
async def list_pods(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    items = await _svc(ctx).list_pods()
    return {"items": items, "total": len(items)}


@router.get("/{pod_id}")
async def get_pod(pod_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    pod = await _svc(ctx).get_pod(pod_id)
    if pod is None:
        raise HTTPException(404, "pod not found")
    return pod


@router.delete("/{pod_id}", dependencies=[Depends(require_admin)])
async def delete_pod(pod_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if not await _svc(ctx).delete_pod(pod_id):
        raise HTTPException(404, "pod not found")
    return {"deleted": True, "pod_id": pod_id}
